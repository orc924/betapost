# Auto-Repost Tool V2: Multi-Account Automated Video Distribution

## Overview

This project is a multi-account automated video distribution system designed for content creators. It supports instant and intelligently scheduled video posting to TikTok, YouTube, Instagram, X (Twitter), and Threads via the Upload-Post.com API. The system leverages OpenAI GPT-4o-mini and Whisper for AI caption generation, provides a comprehensive Discord bot interface for control, and automatically organizes posted videos. Its core purpose is to streamline social media management across multiple platforms, offering flexible scheduling with KPI limits and per-post platform targeting, or immediate posting through Discord commands, all integrated with Google Drive.

## Recent Changes (October 2025)

- **Instant Discord Command Sync (Oct 7)**: **DEPLOYMENT FIX** - Fixed critical issue where slash commands wouldn't appear immediately after publishing. Bot now performs guild-specific command sync on startup (instant) instead of relying solely on global sync (1 hour delay). When bot starts, it automatically syncs all 12 slash commands to each Discord server instantly. Logs show "✅ Slash commands synced to [Server] (12 commands) - commands ready instantly!" confirming successful sync. This ensures commands work immediately in production deployments without waiting.
- **10 Active Accounts Configured (Oct 7)**: All Upload-Post.com accounts synced with correct platforms - aifunnymeme, kreatorflow (adds X), aibrainrottings, aimemejunkiee (adds Threads), Vivi (TikTok/YouTube/Instagram/X/Threads), Melanie (adds Threads), aimoneyinfluence (TikTok/Instagram/Threads only), plus 3 new accounts: Lauren, Ecomchicks (TikTok/YouTube/Instagram/Threads), Katie (YouTube/Instagram/X only).
- **Per-Platform Tracking & Smart Retry System (Oct 7)**: **MAJOR FEATURE** - Implemented comprehensive per-platform upload tracking with automatic retry logic. New `platform_upload_attempts` table logs every upload attempt individually with success/failure status, error reasons, post URLs, and attempt numbers. System now retries failed platforms independently using exponential backoff (5min, 15min, 1hr, 3hr, 6hr) up to 5 attempts. Duplicate prevention enhanced to check already-successful platforms per account+file+platform combination. Posts marked as 'partial' when some platforms succeed, automatically retrying only failed platforms. Discord notifications show detailed per-platform status with ✅ success (URLs), ⏳ retrying (attempt X/5), and ❌ failed (after max retries). Only marks posts as 'posted' when ALL platforms succeed. Provides complete audit trail for troubleshooting and ensures maximum platform reach.
- **Instagram Auto-Validation & Transcoding (Oct 7)**: **CRITICAL FIX** - Implemented pre-upload video validation and automatic transcoding to prevent Instagram failures. System now uses ffprobe to check video specs (resolution, codec, fps) before upload. Videos below Instagram's 720px minimum width are automatically transcoded to 1080×1920 using ffmpeg. When validation fails, Instagram is cleanly skipped with a detailed reason (e.g., "Video incompatible: Width 704px below minimum 720px"). Discord notifications now show per-platform results with emojis: successful platforms display URLs, skipped platforms show specific error reasons. This eliminates "container processing failed" errors and ensures users know exactly why any platform was excluded.
- **Cross-Account Collision Prevention (Oct 6)**: **CRITICAL FIX** - Implemented global time slot coordination to prevent Upload-Post.com API rejections. The scheduler now ensures no two different accounts post within 5 minutes of each other. System queries all scheduled posts across all accounts before assigning times, automatically resolving conflicts by advancing in 5-minute increments. If a day becomes fully saturated, posts automatically roll to the next day at 9 AM. All 144 posts rescheduled with verified zero collisions (minimum gap: 6.0 minutes). Per-account spacing rules preserved.
- **Recursive Folder Scanning (Oct 6)**: **NEW FEATURE** - Google Drive monitor now automatically scans all subfolders recursively. When scheduling videos from a folder, the system finds ALL videos in the entire folder tree, not just the top level. "Posted" folders are automatically excluded from scans to prevent re-scheduling already-posted videos.
- **Autocomplete Removed from Critical Commands (Oct 6)**: **PERFORMANCE FIX** - Removed autocomplete decorators from `/schedule` and `/set_kpi` commands. Autocomplete dropdowns added 1-2 second delays that caused Discord interactions to expire (3-second timeout), resulting in "Unknown interaction" errors. Commands now require manual input but execute instantly without timeouts.
- **Posted Folder Auto-Organization (Oct 6)**: **EXISTING FEATURE VERIFIED** - System automatically moves successfully posted videos to a "Posted" subfolder in Google Drive. This prevents re-uploading and provides clear organization. The recursive scanner skips "Posted" folders to avoid detecting already-posted videos.
- **Multi-Account Video Sharing - RESOLVED (Oct 6)**: **CRITICAL FIX CONFIRMED WORKING** - Successfully tested cross-account video sharing. The composite unique constraint `(account_id, drive_file_id)` allows multiple accounts to schedule the same video from shared Google Drive folders. Duplicate detection correctly filters by username, only blocking true duplicates (same file + same account).
- **7 Active Accounts Configured (Oct 6)**: kreatorflow (51 posts), Melanie (31 posts), Vivi (30 posts), aibrainrottings (14 posts), aifunnymeme (9 posts), aimemejunkiee (9 posts), aimoneyinfluence (0 posts). Total: 144 scheduled posts across 6 active accounts with collision-free scheduling.
- **Database Verification System (Oct 6)**: **CRITICAL FIX** - Implemented baseline-delta verification for `/schedule` command to ensure database writes complete successfully. System captures pending post count BEFORE scheduling, compares with count AFTER scheduling, and shows "Queue: X → Y posts" progression to users.
- **Bangkok Timezone (Oct 6)**: Changed system timezone from New York (EDT) to Bangkok (GMT+7) for easier schedule management. All times in Discord commands, schedules, and logs now display in Bangkok time.
- **PostgreSQL Database Migration (Oct 6)**: **CRITICAL UPGRADE** - Migrated from JSON file storage to shared PostgreSQL database. This ensures both development and published versions use the same data, eliminating sync issues. All accounts, scheduled posts, posting history, and rolling metrics now persist in a centralized database accessible across deployments.
- **Bulletproof Duplicate Prevention (Oct 6)**: Fixed critical bug where videos could be re-uploaded after being posted. The duplicate checker now consults BOTH the queue AND posting history, creating permanent memory of all uploaded videos. This prevents the same video from being posted twice, even after it's removed from the active queue.
- **Queue Safety System (Oct 6)**: Implemented comprehensive queue safety mechanisms to prevent old/wrong videos from being posted:
  - Auto-reset stuck "processing" posts on startup (5-minute timeout)
  - New `/clear_account` command for emergency queue cleanup (removes ALL posts for an account)
  - Enhanced duplicate prevention checking drive_file_id + username + platforms across queue AND history
  - Startup diagnostics to detect and handle edge cases
- **Platform Selection for Scheduled Posts**: Users can now select specific platforms for each scheduled post using the `/schedule` command. Options include all platforms, or individual selection of TikTok, YouTube, Instagram, X (Twitter), or Threads.
- **Enhanced Discord Commands**: Fixed timeout issues in `/kpi` and `/status` commands by implementing deferred responses.
- **Backward Compatibility**: Scheduler automatically handles legacy posts without platform selection by using account default platforms.

## User Preferences

Preferred communication style: Simple, everyday language.

## System Architecture

### Application Architecture

The system uses an event-driven monitoring pattern with scheduled polling, primarily controlled via a Discord bot UI. A Google Drive monitor polls for new videos, initiating a processing pipeline that includes detection, download, AI caption generation, and multi-platform upload. The Discord bot utilizes an async/await pattern, while the video processing pipeline is synchronous. This polling approach was chosen for its simplicity in deployment compared to complex webhook setups.

### Component Architecture

1.  **Google Drive Monitor (`google_drive_monitor.py`)**: Detects and downloads new video files (mp4, mov, avi, mkv) from a monitored Google Drive folder using OAuth 2.0. It tracks processed files to prevent reprocessing. **Now supports recursive folder scanning** - automatically finds all videos in subfolders. Automatically excludes "Posted" folders from scans. After successful uploads, videos are moved to a "Posted" subfolder for organization.
2.  **AI Caption Generator (`ai_caption_generator.py`)**: Generates platform-optimized captions using OpenAI GPT-4o-mini, analyzing video frames and audio (via OpenAI Whisper) to ensure contextually relevant and engaging content. It supports 5 configurable brand voice personality types.
3.  **Safe Multi-Platform Uploader (`safe_uploader.py`)**: Manages video uploads to various social media platforms through the Upload-Post.com API, incorporating shadowban prevention features such as daily posting limits, random delays, and posting history tracking. **Now includes Instagram-specific validation** using ffprobe to check video resolution, codec, and fps before upload. Videos below Instagram's 720px minimum width are automatically transcoded to 1080×1920 using ffmpeg. Failed validations are tracked with detailed skip reasons for user visibility.
4.  **Discord Bot (`discord_bot.py`)**: Serves as the primary user interface, providing commands for starting/stopping monitoring, checking status and history, modifying settings, and receiving real-time notifications.

### Configuration Management

The system supports two configuration modes: file-based (`config.json`) for traditional deployments and environment-based (`config_replit.py`) for Replit deployments using Secrets. This design ensures portability across different environments without code changes.

### Data Storage

**PostgreSQL Database (Primary Storage)**: The system uses a shared PostgreSQL database for all persistent data, ensuring consistency between development and published deployments. Database schema includes:
- **Accounts Table**: Stores account configurations (username, KPI limits, folder IDs, enabled platforms)
- **Scheduled Posts Table**: Manages video scheduling queue with drive file IDs, timestamps, status tracking (pending/processing/posted/partial/failed), and platform assignments
- **Posting History Table**: Records all posted videos with timestamps, platforms, success status, and API responses
- **Rolling Metrics Table**: Tracks 24-hour rolling post counts per account and platform for KPI enforcement
- **Platform Upload Attempts Table**: Logs every individual platform upload attempt with success/failure status, error reasons, post URLs, attempt numbers, and timestamps for complete audit trail and retry logic

**File Storage**: OAuth tokens (`token.json`) and temporary video downloads are still file-based. Downloaded videos are temporarily stored during processing and then cleaned up.

**Database Package**: SQLAlchemy ORM models in `database/` directory provide type-safe access to PostgreSQL with proper relationships, constraints, and timezone-aware timestamps.

### Error Handling & Resilience

Includes retry logic for Google Drive and Upload-Post API calls with exponential backoff. The system is designed for graceful degradation, allowing operations to continue even if individual platform uploads or video processing steps fail.

### Security Considerations

Sensitive credentials are stored in environment variables or Replit Secrets. Google OAuth uses a secure flow with minimal `drive.readonly` scope.

## External Dependencies

### Third-Party APIs

1.  **Google Drive API**: For monitoring and downloading videos from Google Drive. Uses OAuth 2.0 authentication.
2.  **OpenAI API**: Utilized for generating AI captions (GPT-4o-mini) and transcribing audio (Whisper) from videos.
3.  **Upload-Post.com API**: Facilitates video uploads to TikTok, YouTube, Instagram, X (Twitter), and Threads.
4.  **Discord Bot API**: Powers the Discord bot for user interaction and notifications.

### Python Libraries

Key libraries include `discord.py`, `google-api-python-client`, `google-auth`, `openai`, `opencv-python`, `requests`, and `Pillow`.

### System Dependencies

`ffmpeg` is required for audio extraction from video files.

### Platform-Specific Requirements

The system adheres to platform-specific requirements and limitations for TikTok, YouTube, Twitter/X, and Threads, including API usage policies, video size/length limits, and daily upload quotas.

### Environment Variables

Required environment variables include `GOOGLE_DRIVE_FOLDER_ID`, `GOOGLE_CREDENTIALS_JSON`, `OPENAI_API_KEY`, `UPLOAD_POST_API_KEY`, and `DISCORD_BOT_TOKEN`. Optional variables like `POLLING_INTERVAL` and `AI_BRAND_VOICE` are also supported.