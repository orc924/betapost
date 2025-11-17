# Auto-Repost Tool V2: Multi-Account Automated Video Distribution

## Overview

This project is a multi-account automated video distribution system for content creators. It automates video posting to TikTok, YouTube, Instagram, X (Twitter), and Threads via the Upload-Post.com API. Key features include AI caption generation using OpenAI GPT-4o-mini and Whisper, a Discord bot interface for control, and automated video organization. The system streamlines social media management with flexible scheduling, KPI limits, per-post platform targeting, and immediate posting, all integrated with Google Drive. The core purpose is to maximize social media reach and engagement for content creators by automating repetitive tasks and ensuring content is distributed efficiently across multiple platforms.

## Recent Changes

**November 17, 2025 - COMPLETE Multi-Server Guild Isolation Fix:**
- **FIXED 10 CRITICAL CROSS-SERVER DATA LEAKS**:
  1. Scheduler Notifications - Fixed guild_id undefined error, scheduler extracts guild_id from post data and uses per-guild notification channels
  2. Database Schema - Dropped legacy ix_accounts_username unique index that prevented same username across servers
  3. get_due_posts() - Added guild_id to returned post data so scheduler knows which server owns each post
  4. Notification Routing - All scheduler notifications route to correct guild-specific channel instead of global channel
  5. `/scheduled` command - Now filters posts by server (guild_id parameter)
  6. `/delete_post` command - Now only shows posts from user's server
  7. `/instant` command - Now only finds accounts from user's server
  8. `/set_cta` command - Now only modifies accounts from user's server
  9. `/view_cta` command - Now only shows accounts from user's server
  10. `/remove_cta` command - Now only manages accounts from user's server
- **Enhanced Error Handling**: Fixed autocomplete crash in `/scheduled` command that caused interaction timeouts
- **Server Isolation Verified**: Kreatorflow Admin (11 accounts) and luna ops (1 account: Luna) operate completely independently
- **Architecture**: Scheduler processes posts from all guilds but sends notifications ONLY to owning guild's channel. All Discord commands filter by guild_id.
- **Prevention**: NULL guild_id accounts blocked at startup, composite unique constraint enforced, per-guild filtering in ALL commands and queries

**November 7, 2025 - API Endpoint Correction:**
- **CRITICAL FIX**: Reverted incorrect endpoint change from Nov 5th
- Correct upload endpoint is `/api/upload` (not `/api/upload_videos` which returns 404)
- Profiles endpoint `/api/uploadposts/users` is correct and working
- System now working with proper Upload-Post API endpoints

**November 5, 2025 - Upload-Post API Investigation (PARTIALLY INCORRECT):**
- ~~Fixed upload endpoint: `/api/upload` → `/api/upload_videos`~~ (This was wrong - reverted on Nov 7)
- ✅ Fixed profiles endpoint: `/api/profiles` → `/api/uploadposts/users` (This was correct)
- Implemented auto-detection of connected platforms from Upload-Post API to prevent uploads to disconnected platforms
- Enhanced profile validation to parse correct API response structure with `profiles` array and `social_accounts` object
- Database cleanup: Marked 101 old failed posts as complete
- **Known Issue**: Some accounts have platform connection mismatches in Upload-Post.com dashboard (requires manual reconnection by user)

**October 19, 2025 - Platform Configuration Fix:**
- **CRITICAL FIX**: Upload-Post API returns 400 Bad Request when platforms in account config don't match actual connected platforms in Upload-Post dashboard
- Updated all 10 accounts with correct platform configurations matching their Upload-Post dashboard connections exactly
- Verified Vivi account successfully posts to all 4 connected platforms (TikTok, Instagram, X, Threads)
- All 97 pending scheduled posts updated with correct platform assignments
- System now ready for production deployment

**October 12, 2025 - Scheduler Timezone Bug Fix:**
- Fixed critical bug where `get_due_posts()` compared UTC database timestamps to New York timezone, causing posts to be stuck in "pending" state
- Changed scheduler to use UTC for all time comparisons, ensuring posts are processed when due
- Scheduler now properly processes all overdue posts (not just those within ±10 minute window)

## User Preferences

Preferred communication style: Simple, everyday language.

## System Architecture

### Application Architecture

The system employs an event-driven monitoring pattern with scheduled polling, primarily controlled via a Discord bot UI. A Google Drive monitor initiates a processing pipeline for video detection, download, AI caption generation, and multi-platform upload. The Discord bot uses an async/await pattern, while the video processing pipeline is synchronous. This polling approach was chosen for its deployment simplicity over complex webhook setups.

### Component Architecture

1.  **Google Drive Monitor**: Detects and downloads new video files from monitored Google Drive folders, including recursive subfolder scanning. It excludes "Posted" folders and moves successfully uploaded videos to a "Posted" subfolder. **Automatic Monitoring**: Runs every 10 minutes to scan all accounts' folders for new videos and automatically schedules them - no manual intervention required.
2.  **AI Caption Generator**: Creates platform-optimized captions using OpenAI GPT-4o-mini and Whisper, supporting 5 configurable brand voice personality types. Supports optional per-account call-to-action (CTA) messages that are automatically appended to all AI-generated captions when configured in the database.
3.  **Safe Multi-Platform Uploader**: Manages video uploads via the Upload-Post.com API, incorporating shadowban prevention (daily limits, random delays, history tracking). It includes Instagram-specific validation with `ffprobe` and automatic transcoding to 1080x1920 using `ffmpeg` for incompatible videos, providing detailed skip reasons for users.
4.  **Discord Bot**: The primary user interface for commands (start/stop monitoring, status, history, settings) and real-time notifications. **Multi-Server Support**: Bot can be safely deployed to multiple Discord servers with complete account isolation - each server only sees and manages its own accounts. The system uses strict guild-based filtering (`discord_guild_id`) to prevent cross-server data leaks. The `/scheduled` command displays individual platform posting times with dual-timezone support (US Eastern and Thailand), showing smart-scheduled retry times when platforms hit daily limits. URLs containing emojis (e.g., TikTok usernames with emojis) are automatically URL-encoded for proper Discord link display while preserving existing percent-encoded sequences. CTA management commands (`/set_cta`, `/view_cta`, `/remove_cta`) allow easy configuration of account-specific call-to-action messages. The `/assign_guild` command allows migrating accounts between Discord servers.

### Configuration Management

The system supports file-based (`config.json`) and environment-based (`config_replit.py` using Replit Secrets) configurations for portability.

### Data Storage

**PostgreSQL Database**: Serves as the primary persistent storage, ensuring data consistency across deployments. It includes tables for:
-   **Accounts**: Stores account configurations (username, Upload-Post profile name mapping, KPI limits, folder IDs, enabled platforms, optional CTA, Discord server association). The `discord_guild_id` field associates each account with a specific Discord server, enabling complete multi-server isolation. The `uploadpost_profile_name` field maps bot usernames to actual Upload-Post.com profiles, ensuring videos post to the correct social media accounts. The `caption_cta` field stores an optional call-to-action message that gets automatically appended to all AI-generated captions for that account.
-   **Scheduled Posts**: Manages the video scheduling queue with file IDs, timestamps, status (pending/processing/posted/partial/failed), and platform assignments.
-   **Posting History**: Records all posted videos with timestamps, platforms, success status, and API responses.
-   **Rolling Metrics**: Tracks 24-hour post counts per account/platform for KPI enforcement.
-   **Platform Upload Attempts**: Logs individual upload attempts per platform with success/failure, errors, URLs, and attempt numbers for auditing and retry logic.

**File Storage**: OAuth tokens (`token.json`) and temporary video downloads are stored as files.

### Error Handling & Resilience

The system includes comprehensive error tracking with user-friendly explanations and intelligent retry logic:

**Infinite Retry System with Smart Rescheduling:**
- Attempt 1: 5 minutes
- Attempt 2: 15 minutes
- Attempt 3: 1 hour
- Attempt 4: 3 hours
- Attempt 5: 6 hours
- After 5 attempts: Post automatically rescheduled for 24 hours later with fresh attempt counter
- **No permanent failures** - videos keep retrying until successful
- System prevents API spam by enforcing 24-hour wait between retry cycles

**Error Infrastructure:**
- **User-Friendly Error Messages**: Raw API errors are normalized into clear explanations (e.g., "TikTok daily limit: Too many posts in 24h via API" instead of raw JSON errors)
- **/errors Discord Command**: Shows all active platform failures with retry times and clear explanations
- **Enhanced Notifications**: Upload notifications display ALL platforms (including those skipped before upload) with exact retry times in dual-timezone format (US Eastern and Thailand). Format: "❌ TikTok: Daily limit - will retry at 🇺🇸 12:41 PM • 🇹🇭 09:41 PM"
- **Per-Platform Tracking**: Individual platform failures are tracked in `platform_upload_attempts` table with attempt numbers, error reasons, and timestamps
- **Scheduled-Time Respect**: Retry queue honors scheduled_at timestamps to ensure posts wait the full 24 hours before being retried
- **Smart Retry Calculation**: When platforms are skipped due to daily limits before uploading, retry times are calculated dynamically from the account's rolling 24-hour window, ensuring accurate retry timestamps even without database records

**Folder Organization:**
- Successful uploads → Videos moved to "Posted" subfolder
- Failed videos → Automatically rescheduled for 24h later (no permanent failures, no "Failed to Post" folder)
- Partial success → Videos kept in place for platform-specific retries, then moved to "Posted" when all platforms complete

**Platform-Specific Daily Limits with Smart Rescheduling:**
- **TikTok/YouTube**: Rolling 24h daily limit check bypassed at upload time - system attempts upload and lets the platform API decide the actual limit. This allows 10+ posts if the platform permits it. Account-level KPI limits (default 10 posts) are still enforced.
- **Instagram/X/Threads**: Strict pre-upload limit enforcement (15 posts per account per 24h) with retry scheduling
- **Smart Retry Scheduling**: When a platform hits its daily limit, the system calculates the exact time when the rolling 24h window will have space (based on when the oldest post drops off) and schedules a retry for that specific time
- Posts continue to available platforms when one platform hits limit, with limited platforms automatically rescheduled
- Clear skip reasons logged for platforms at limit with retry time displayed (e.g., "Daily limit reached - scheduled retry for 11:09 AM")
- Design choice: TikTok/YouTube bypass daily limits based on user's successful experience with 10+ posts, but KPI limits prevent excessive API usage

**Auto-Recovery System:**
- Detects stuck posts (pending >10 minutes) on bot startup
- Automatically reschedules stuck posts to process immediately
- Prevents missed uploads from app restarts or crashes
- Runs every bot startup for maximum reliability

**Additional Resilience:**
- **Stale File ID Recovery**: Automatically detects and recovers from stale Google Drive file IDs when files are moved/reorganized. System searches by filename, retrieves fresh ID, and updates database - ensuring multi-day scheduling works reliably even when files are reorganized.
- Graceful degradation for individual platform failures
- Upload-Post API verification before retrying
- Duplicate detection prevents scheduling the same video twice
- Cross-account collision prevention (5-minute minimum gap between posts)
- **/delete_account** command with confirmation for safe account removal

### Security Considerations

Sensitive credentials are stored in environment variables or Replit Secrets. Google OAuth uses a secure flow with `drive.readonly` scope.

## External Dependencies

### Third-Party APIs

1.  **Google Drive API**: For monitoring and downloading videos.
2.  **OpenAI API**: For AI caption generation (GPT-4o-mini) and audio transcription (Whisper).
3.  **Upload-Post.com API**: For multi-platform video uploads (TikTok, YouTube, Instagram, X, Threads).
4.  **Discord Bot API**: For user interaction and notifications.

### Python Libraries

Key libraries include `discord.py`, `google-api-python-client`, `google-auth`, `openai`, `opencv-python`, `requests`, `Pillow`, and SQLAlchemy.

### System Dependencies

`ffmpeg` is required for video transcoding and audio extraction.

### Environment Variables

Required variables include `GOOGLE_DRIVE_FOLDER_ID`, `GOOGLE_CREDENTIALS_JSON`, `OPENAI_API_KEY`, `UPLOAD_POST_API_KEY`, and `DISCORD_BOT_TOKEN`.