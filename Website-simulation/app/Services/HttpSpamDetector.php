<?php

namespace App\Services;

use App\Contracts\SpamDetector;
use App\Models\Message;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Facades\Log;
use Throwable;

/**
 * Spam / scam detector backed by the Python model in /spam-ai (served by spam-ai/serve.py).
 *
 * Design rules:
 *  - FAIL-OPEN: any problem (service down, slow, bad answer) returns null, so the message is simply
 *    left unscanned and chat keeps working.
 *  - SHORT TIMEOUTS: the gateway is a single-process loop, so a slow call would stall every socket.
 *  - CIRCUIT BREAKER: after a failure we stop calling the service for `cooldown` seconds instead of
 *    paying the timeout on every message. (The detector is a singleton, so the state lives as long
 *    as the gateway process does.)
 */
class HttpSpamDetector implements SpamDetector
{
    private const LABELS = ['ham', 'spam', 'scam'];

    /** Unix time (float) before which we do not call the service again. */
    private float $retryAfter = 0.0;

    public function classify(Message $message): ?array
    {
        $text = (string) $message->body;
        if (trim($text) === '') {
            return null;
        }

        $cfg = config('chat.spam');
        if (microtime(true) < $this->retryAfter) {
            return null; // circuit open
        }

        try {
            $response = Http::acceptJson()
                ->connectTimeout((float) $cfg['connect_timeout'])
                ->timeout((float) $cfg['timeout'])
                ->post(rtrim((string) $cfg['url'], '/').'/classify', ['text' => $text]);

            if (! $response->successful()) {
                throw new \RuntimeException('AI service answered HTTP '.$response->status());
            }

            $verdict = $this->parse($response->json());
        } catch (Throwable $e) {
            $this->retryAfter = microtime(true) + (float) $cfg['cooldown'];
            Log::warning(sprintf(
                'Spam AI unavailable (%s); messages will be left unscanned for %ds.',
                $e->getMessage(), (int) $cfg['cooldown']
            ));

            return null;
        }

        return $this->applyThreshold($verdict, (float) $cfg['threshold']);
    }

    /**
     * Validate the service's answer; never trust the shape of a remote response.
     *
     * @return array{label: string, score: float, reasons: list<string>}
     */
    private function parse(mixed $data): array
    {
        if (! is_array($data)
            || ! in_array($data['label'] ?? null, self::LABELS, true)
            || ! is_numeric($data['score'] ?? null)) {
            throw new \UnexpectedValueException('AI service returned an invalid answer.');
        }

        $reasons = collect(is_array($data['reasons'] ?? null) ? $data['reasons'] : [])
            ->filter(fn ($r) => is_string($r) && $r !== '')
            ->map(fn (string $r) => mb_substr($r, 0, 120))
            ->take(6)
            ->values()
            ->all();

        return [
            'label' => $data['label'],
            'score' => max(0.0, min(1.0, (float) $data['score'])),
            'reasons' => $reasons,
        ];
    }

    /**
     * `score` is the model's probability that the message is NOT ham. A spam/scam label that is not
     * confident enough is downgraded to ham, which keeps false alarms down (tune CHAT_SPAM_THRESHOLD).
     */
    private function applyThreshold(array $verdict, float $threshold): array
    {
        if ($verdict['label'] !== 'ham' && $verdict['score'] < $threshold) {
            return ['label' => 'ham', 'score' => $verdict['score'], 'reasons' => []];
        }
        if ($verdict['label'] === 'ham') {
            $verdict['reasons'] = [];
        }

        return $verdict;
    }
}
