# Auto-Repost Tool V2: Multi-Account Automated Video Distribution

## Overview

This is a **multi-account automated video distribution system** with two posting modes: **(1) instant posting** and **(2) intelligent scheduled posting**. The system posts videos to TikTok, YouTube, and Instagram using Upload-Post.com API, generates AI captions with OpenAI GPT-4o-mini and Whisper, includes comprehensive Discord bot interface, and automatically moves posted videos to organized folders.

**Core Purpose:** Enable content creators to manage multiple social media accounts, schedule videos throughout the day with KPI limits, or post instantly - all from Discord commands with Google Drive integration.

**Key Features:**
- 🔢 **Multi-account support** - Manage unlimited Upload-Post usernames
- 📊 **KPI tracking** - Per-platform 24-hour rolling window limits (optional: 0 = unlimited)
- ⏰ **Smart scheduling** - Randomized posting between 9am-1am NY time
- ⚡ **Instant posting** - Post immediately from Discord commands
- 📁 **Auto-organization** - Videos automatically moved to "Posted" folder
- 🤖 **AI captions** - Platform-optimized captions with video + audio analysis (no hashtags by default)
- 🌏 **Dual timezone** - Shows both NY and Bangkok times with correct dates

## User Preferences

Preferred communication style: Simple, everyday language.

## System Architecture

### Application Architecture

**Pattern:** Event-driven monitoring with scheduled polling
- Discord bot serves as the primary user interface and control layer
- Google Drive monitor runs on a configurable polling interval (default: 5 minutes)
- Processing pipeline: Detection → Download → Caption Generation → Multi-platform Upload
- Async/await pattern for Discord bot operations
- Synchronous processing for video pipeline

**Rationale:** Polling approach chosen over webhooks because Google Drive webhook setup is complex and requires public endpoints. Polling is simpler for deployment on platforms like Replit.

### Component Architecture

**1. Google Drive Monitor (`google_drive_monitor.py`)**
- **Purpose:** Detects new video files in monitored folder
- **Authentication:** OAuth 2.0 with token refresh
- **State Management:** Tracks processed files in JSON file to avoid reprocessing
- **Video Formats:** Supports mp4, mov, avi, mkv
- **Download Strategy:** Streams large files to disk to handle memory constraints

**2. AI Caption Generator (`ai_caption_generator.py`)**
- **Purpose:** Generates unique captions for each platform using OpenAI GPT-4
- **Model:** GPT-4o-mini (cost-effective, fast)
- **Brand Voice System:** 5 configurable personality types (energetic, professional, casual, funny, inspirational)
- **Platform Optimization:** Respects character limits, hashtag counts, and style preferences per platform
- **Video Analysis:** 
  - Extracts 10 frames evenly spread across video duration for comprehensive visual context
  - Transcribes audio using OpenAI Whisper API for speech/narration understanding
  - Caches transcripts per video to avoid redundant API calls across platforms

**3. Safe Multi-Platform Uploader (`safe_uploader.py`)**
- **Purpose:** Uploads videos to platforms via Upload-Post.com API with shadowban prevention
- **Shadowban Prevention Features:**
  - Daily posting limits per platform (TikTok: 3, YouTube: 2, Twitter: 5)
  - Random delays between posts (30-120 seconds)
  - Posting history tracking with JSON persistence
  - Platform-specific safety checks
- **API Integration:** Upload-Post.com handles actual platform APIs (TikTok Content Posting API, YouTube Data API, Twitter API v2)

**4. Discord Bot (`discord_bot.py`)**
- **Purpose:** Provides user interface for control and monitoring
- **Commands:**
  - `/start` - Begin automated monitoring
  - `/stop` - Pause monitoring
  - `/status` - View system status and recent activity
  - `/history` - View posting history
  - `/settings` - View/modify configuration
- **Monitoring Loop:** Async task that runs on configurable interval
- **Notifications:** Real-time updates on new videos, successful posts, errors

### Configuration Management

**Two Modes:**
1. **File-based** (`config.json`): Traditional deployment
2. **Environment-based** (`config_replit.py`): Replit deployment using Secrets

**Key Design Decision:** Separate configuration modules for different deployment targets, allowing same codebase to run locally or on Replit without code changes.

### Data Storage

**File-based Persistence:**
- `processed_files.json` - Tracks which Drive files have been processed
- `posting_history.json` - Records all uploads with timestamps, platforms, status
- `token.json` - Google OAuth refresh token
- Downloaded videos stored temporarily then cleaned up

**Rationale:** File-based storage chosen over database for simplicity and portability. Scale is low (single user, few videos per day), so performance is not a concern.

### Error Handling & Resilience

**Retry Logic:**
- Google Drive API calls retry on network errors
- Upload-Post API calls retry with exponential backoff
- Failed uploads logged but don't stop monitoring loop

**Graceful Degradation:**
- If one platform fails, others continue
- Missing optional configs use sensible defaults
- Monitoring continues even if individual video processing fails

### Security Considerations

**API Keys:** All sensitive credentials stored in environment variables or Replit Secrets
**Google OAuth:** Uses OAuth 2.0 flow with automatic token refresh
**Scope Minimization:** Google Drive access is read-only

## External Dependencies

### Third-Party APIs

**1. Google Drive API**
- **Purpose:** Monitor folder and download videos
- **Authentication:** OAuth 2.0 (credentials.json + token.json)
- **Scope:** `drive.readonly`
- **Rate Limits:** 1000 queries per 100 seconds per user
- **Cost:** Free

**2. OpenAI API**
- **Purpose:** Generate platform-specific captions and transcribe audio
- **Models:** 
  - GPT-4o-mini (captions)
  - Whisper (audio transcription)
- **Authentication:** API key (bearer token)
- **Estimated Cost:** $0.02-0.08 per video (captions + transcription)
- **Rate Limits:** Tier-based, typically sufficient for this use case

**3. Upload-Post.com API**
- **Purpose:** Upload videos to TikTok, YouTube, Twitter
- **Authentication:** API key
- **Base URL:** `https://api.upload-post.com/v1`
- **Cost:** $12/month subscription
- **Platforms Supported:** TikTok (Content Posting API), YouTube (Data API v3), Twitter (API v2), Instagram
- **Rate Limits:** Managed by service, respects platform limits

**4. Discord Bot API**
- **Purpose:** User interface and notifications
- **Authentication:** Bot token
- **Intents Required:** `message_content`
- **Cost:** Free

### Python Libraries

**Core Dependencies:**
- `discord.py` - Discord bot framework
- `google-api-python-client` - Google Drive API client
- `google-auth` - OAuth authentication
- `openai` - OpenAI API client (GPT-4o-mini + Whisper)
- `opencv-python` - Video frame extraction
- `requests` - HTTP client for Upload-Post API
- `Pillow` - Image processing

**System Dependencies:**
- `ffmpeg` - Audio extraction from video files

**Deployment Considerations:**
- OpenCV requires system libraries (handled by `replit.nix` on Replit)
- ffmpeg installed as system package
- All dependencies pinned to specific versions for stability

### Platform-Specific Requirements

**TikTok:**
- Must use official Content Posting API (via Upload-Post.com)
- 15 posts per day limit per creator (shared across API clients)
- Unaudited API clients limited to 5 users in 24-hour window
- Cannot post to public until API client is audited by TikTok

**YouTube:**
- Daily upload quota: 6 videos per day (default)
- Video processing time varies (not instant)

**Twitter/X:**
- Video size limit: 512MB
- Video length limit: 2 minutes 20 seconds (organic), 10 minutes (Premium)

### Environment Variables

**Required:**
- `GOOGLE_DRIVE_FOLDER_ID` - ID of folder to monitor
- `GOOGLE_CREDENTIALS_JSON` - OAuth credentials (Replit only)
- `OPENAI_API_KEY` - OpenAI API key
- `UPLOAD_POST_API_KEY` - Upload-Post API key
- `DISCORD_BOT_TOKEN` - Discord bot token

**Optional:**
- `POLLING_INTERVAL` - Minutes between checks (default: 5)
- `AI_BRAND_VOICE` - AI personality (default: energetic)

## Recent Changes

### October 5, 2025 - CRITICAL: Fixed Duplicate Notification Race Condition
- **Problem discovered**: Scheduler loop runs every 60 seconds, but video processing (download + caption + upload) takes 90-150 seconds
  - If a post took >60 seconds to process, the next scheduler iteration would pick up the same "pending" post again
  - This caused duplicate Discord notifications (but actual uploads were not duplicated - Upload-Post.com prevented that)
  - User observed: Same video notification sent twice for kreatorflow account
- **Root cause**: Posts were only marked as "posted" AFTER upload completed (line 852 in discord_bot_v2.py)
  - Gap between scheduler picking up post and marking it complete allowed race condition
- **Fix implemented**: Added `mark_as_processing()` method to immediately change status when post is picked up
  - New status flow: pending → processing → posted/failed
  - Status changed to "processing" BEFORE download starts (line 812)
  - Prevents subsequent scheduler iterations from re-processing same post
  - Added `processing_started_at` timestamp for debugging
- **Testing**: Bot restarted with fix active, no duplicates expected going forward

### October 5, 2025 - Per-Platform KPI System
- **Per-platform KPI tracking**: KPI limits now apply separately to each platform
  - Setting KPI to 10 means: 10 TikTok posts + 10 YouTube posts + 10 Instagram posts (30 total)
  - Each platform has independent 24-hour rolling window
  - Posts tracked per-platform with automatic cleanup after 24 hours
  - `/kpi` command shows breakdown: 🎵 TikTok: 3/10 | 📺 YouTube: 5/10 | 📸 Instagram: 2/10

### October 5, 2025 - Multi-Account System V2 with Smart Scheduling
- **Multi-account architecture**: Support unlimited Upload-Post usernames with individual KPI limits
- **KPI tracking system**: 24-hour rolling window from first post (not calendar day reset)
  - Optional KPI: Set to `None` (0 in Discord) for unlimited posting
  - Tracks post timestamps per platform and automatically cleans up posts older than 24 hours
  - KPI limit enforced as rolling window per platform, not daily reset at midnight
- **Smart scheduling**: 
  - If past 9am NY time: First video scheduled 30-60 min from now, rest spread across day
  - If before 9am: Videos scheduled starting at 9am NY time
  - KPI-aware: Automatically respects 24-hour rolling window limits
  - Randomized times between 9am-1am with minute/second jitter
- **Discord Bot V2 commands**:
  - `/set_kpi [username] [limit]` - Set 24-hour post limit (0 = unlimited)
  - `/kpi [username]` - View KPI status (posts in last 24 hours vs limit)
  - `/instantpost [drive_link] [username] [platform]` - Post immediately to specific platform (TikTok/YouTube/Instagram/All)
  - `/schedule [drive_link] [username]` - Schedule with smart timing
  - `/scheduled [username]` - View scheduled posts
  - `/status` - System overview
  - All commands have autocomplete dropdowns for usernames and platforms
- **Auto-organization**: Videos automatically moved to "Posted" folder after upload
- **SQLite scheduling queue**: Persistent queue with pending/posted/failed status tracking
- **Account persistence**: JSON-based account configs with KPI limits and rolling timestamp metrics
- **Dual timezone display**: All scheduled posts show both NY time and Bangkok time with correct dates (Bangkok +11 hours)

### October 5, 2025 - Enhanced Video Analysis & API Fixes
- **Enhanced frame extraction:** Increased from 3 to 10 frames spread evenly across video duration for better AI analysis
- **Audio transcription:** Implemented OpenAI Whisper integration to transcribe video audio/speech
  - Extracts audio using ffmpeg
  - Transcribes with Whisper API
  - Caches transcripts per video to avoid redundant API calls across platforms
  - Automatically clears cache after all platforms processed
- **Fixed Upload-Post.com endpoint:** Corrected from `/upload` to `/api/upload` (resolves 404 errors)
- Installed ffmpeg system dependency for audio extraction

### October 5, 2025 - Initial Replit Setup
- Installed Python 3.11 and all required dependencies via uv package manager
- Created complete project structure with 6 core modules
- Set up environment-based configuration using Replit Secrets
- Fixed critical bug in safe_uploader.py where platform[] form field was being overwritten
  - Changed from dict to list of tuples to preserve multiple platform values
  - Verified with test that requests library correctly encodes all platforms
- Added comprehensive error handling for Google credentials JSON parsing
- Created workflow "Discord Bot" to run main.py automatically
- Added .gitignore to exclude sensitive files and build artifacts

**Status:** System fully operational with enhanced video analysis capabilities. Bot is running and ready to monitor Google Drive folder ID: 1959twcT0yrypi5wU9tIyxbesp7lWL21m