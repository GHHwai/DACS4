<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::table('messages', function (Blueprint $table) {
            // Human-readable reasons from the AI ("contains a link", "asks about an OTP", ...).
            $table->json('spam_reasons')->nullable()->after('spam_score');
        });
    }

    public function down(): void
    {
        Schema::table('messages', function (Blueprint $table) {
            $table->dropColumn('spam_reasons');
        });
    }
};
