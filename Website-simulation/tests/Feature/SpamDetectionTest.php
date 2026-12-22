<?php

namespace Tests\Feature;

use App\Contracts\SpamDetector;
use App\Models\Friendship;
use App\Models\Message;
use App\Models\RealtimeEvent;
use App\Models\User;
use App\Services\ChatService;
use App\Services\HttpSpamDetector;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Http\Client\ConnectionException;
use Illuminate\Http\Client\Request;
use Illuminate\Support\Facades\Http;
use Tests\TestCase;

/** The AI is connected through App\Contracts\SpamDetector; these tests never need the Python service. */
class SpamDetectionTest extends TestCase
{
    use RefreshDatabase;

    private function user(string $name): User
    {
        return User::create([
            'name' => ucfirst($name), 'username' => $name,
            'email' => "{$name}@example.com", 'password' => 'Password1',
        ]);
    }

    private function chatBetween(User $a, User $b)
    {
        Friendship::create([
            'requester_id' => $a->id, 'addressee_id' => $b->id,
            'pair_key' => Friendship::keyFor($a->id, $b->id),
            'status' => Friendship::ACCEPTED, 'accepted_at' => now(),
        ]);

        return app(ChatService::class)->directConversation($a, $b);
    }

    private int $aiCalls = 0;

    /** Pretend the Python service answered with $json (or fail with $json = null). */
    private function fakeAi(?array $json, int $status = 200): void
    {
        config(['chat.spam.enabled' => true, 'chat.spam.driver' => 'http']);
        $this->aiCalls = 0;
        Http::fake(['*' => function () use ($json, $status) {
            $this->aiCalls++;
            if ($json === null) {
                throw new ConnectionException('connection refused');
            }

            return Http::response($json, $status);
        }]);
        $this->app->singleton(SpamDetector::class, fn () => new HttpSpamDetector);
    }

    public function test_scam_verdict_is_stored_exposed_and_pushed_to_members(): void
    {
        $this->fakeAi(['label' => 'scam', 'score' => 0.97, 'reasons' => ['contains a link', 'asks about an OTP / verification code']]);
        [$ann, $bob] = [$this->user('ann'), $this->user('bob')];
        $conv = $this->chatBetween($ann, $bob);

        $message = app(ChatService::class)->send($ann, $conv, 'Gửi mình mã OTP với');

        $message->refresh();
        $this->assertSame('scam', $message->spam_label);
        $this->assertEqualsWithDelta(0.97, $message->spam_score, 0.001);
        $this->assertSame(['contains a link', 'asks about an OTP / verification code'], $message->spam_reasons);
        $this->assertNotNull($message->scanned_at);

        $payload = $message->toPayload();
        $this->assertSame('scam', $payload['spam_label']);
        $this->assertCount(2, $payload['spam_reasons']);

        // Both members' open sockets are told, because the gateway may have delivered the message before the verdict.
        $events = RealtimeEvent::where('type', 'message_flagged')->get();
        $this->assertEqualsCanonicalizing([$ann->id, $bob->id], $events->pluck('user_id')->all());
        $this->assertSame($message->id, $events->first()->payload['message_id']);
        $this->assertSame('scam', $events->first()->payload['spam_label']);

        Http::assertSent(fn (Request $r) => str_ends_with($r->url(), '/classify') && $r['text'] === 'Gửi mình mã OTP với');
    }

    public function test_normal_messages_are_stored_as_ham_without_noise(): void
    {
        $this->fakeAi(['label' => 'ham', 'score' => 0.03, 'reasons' => ['ignored']]);
        [$ann, $bob] = [$this->user('ann'), $this->user('bob')];

        $message = app(ChatService::class)->send($ann, $this->chatBetween($ann, $bob), 'mai đi học nhé');

        $this->assertSame('ham', $message->fresh()->spam_label);
        $this->assertSame([], $message->toPayload()['spam_reasons']);
        $this->assertSame(0, RealtimeEvent::where('type', 'message_flagged')->count());
    }

    public function test_low_confidence_spam_is_downgraded_to_ham_by_the_threshold(): void
    {
        config(['chat.spam.threshold' => 0.6]);
        $this->fakeAi(['label' => 'scam', 'score' => 0.55, 'reasons' => ['mentions an amount of money']]);
        [$ann, $bob] = [$this->user('ann'), $this->user('bob')];

        $message = app(ChatService::class)->send($ann, $this->chatBetween($ann, $bob), 'mình chuyển khoản 120k tiền pizza');

        $this->assertSame('ham', $message->fresh()->spam_label);
        $this->assertSame(0, RealtimeEvent::where('type', 'message_flagged')->count());
    }

    public function test_chat_still_works_when_the_ai_is_down_and_the_circuit_breaker_stops_retries(): void
    {
        $this->fakeAi(null);
        [$ann, $bob] = [$this->user('ann'), $this->user('bob')];
        $conv = $this->chatBetween($ann, $bob);
        $chat = app(ChatService::class);

        $first = $chat->send($ann, $conv, 'hello');
        $second = $chat->send($ann, $conv, 'hello again');

        $this->assertNotNull($first->id);                       // delivered...
        $this->assertNull($first->fresh()->spam_label);         // ...but unscanned (fail-open)
        $this->assertNull($second->fresh()->scanned_at);
        $this->assertSame(1, $this->aiCalls);                   // second message did not pay for another timeout
    }

    public function test_bad_answers_from_the_service_are_ignored(): void
    {
        foreach ([
            [['label' => 'dangerous', 'score' => 0.9], 200],   // unknown label
            [['label' => 'scam'], 200],                        // no score
            [['label' => 'scam', 'score' => 0.9], 500],        // server error
        ] as $i => [$json, $status]) {
            $this->fakeAi($json, $status);
            [$ann, $bob] = [$this->user("a{$i}"), $this->user("b{$i}")];

            $message = app(ChatService::class)->send($ann, $this->chatBetween($ann, $bob), 'hello');

            $this->assertNull($message->fresh()->spam_label, "case {$i} should leave the message unscanned");
        }
    }

    public function test_the_switch_turns_scanning_off(): void
    {
        $this->fakeAi(['label' => 'scam', 'score' => 0.99, 'reasons' => []]);
        config(['chat.spam.enabled' => false]);
        [$ann, $bob] = [$this->user('ann'), $this->user('bob')];

        $message = app(ChatService::class)->send($ann, $this->chatBetween($ann, $bob), 'Chúc mừng bạn trúng thưởng');

        $this->assertNull($message->fresh()->spam_label);
        $this->assertSame(0, $this->aiCalls);
        $this->assertSame(0, Message::whereNotNull('scanned_at')->count());
    }
}
