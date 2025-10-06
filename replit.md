# Auto-Repost Tool V2: Multi-Account Automated Video Distribution

## Overview

This project is a multi-account automated video distribution system designed for content creators. It supports instant and intelligently scheduled video posting to TikTok, YouTube, Instagram, X (Twitter), and Threads via the Upload-Post.com API. The system leverages OpenAI GPT-4o-mini and Whisper for AI caption generation, provides a comprehensive Discord bot interface for control, and automatically organizes posted videos. Its core purpose is to streamline social media management across multiple platforms, offering flexible scheduling with KPI limits and per-post platform targeting, or immediate posting through Discord commands, all integrated with Google Drive.

## Recent Changes (October 2025)

- **Bulletproof Duplicate Prevention (Oct 6)**: Fixed critical bug where videos could be re-uploaded after being posted. The duplicate checker now consults BOTH the queue AND posting history, creating permanent memory of all uploaded videos. This prevents the same video from being posted twice, even after it's removed from the active queue.
- **Queue Safety System (Oct 6)**: Implemented comprehensive queue safety mechanisms to prevent old/wrong videos from being posted:
  - Auto-reset stuck "processing" posts on startup (5-minute timeout)
  - New `/clear_account` command for emergency queue cleanup (removes ALL posts for an account)
  - Enhanced duplicate prevention checking drive_file_id + username + platforms across queue AND history
  - Startup diagnostics to detect and handle edge cases
- **Robust Duplicate Prevention (Oct 6)**: Comprehensive failsafe to prevent the same video from being posted twice. The system checks both the scheduling queue AND posting history before uploading, comparing drive_file_id, username, and platforms to block duplicates.
- **Platform Selection for Scheduled Posts**: Users can now select specific platforms for each scheduled post using the `/schedule` command. Options include all platforms, or individual selection of TikTok, YouTube, Instagram, X (Twitter), or Threads.
- **Enhanced Discord Commands**: Fixed timeout issues in `/kpi` and `/status` commands by implementing deferred responses.
- **Backward Compatibility**: Scheduler automatically handles legacy posts without platform selection by using account default platforms.
- **Instagram Collab Posts**: Researched Upload-Post API - Instagram collaborator posts are not supported (requires Meta Graph API).

## User Preferences

Preferred communication style: Simple, everyday language.

## System Architecture

### Application Architecture

The system uses an event-driven monitoring pattern with scheduled polling, primarily controlled via a Discord bot UI. A Google Drive monitor polls for new videos, initiating a processing pipeline that includes detection, download, AI caption generation, and multi-platform upload. The Discord bot utilizes an async/await pattern, while the video processing pipeline is synchronous. This polling approach was chosen for its simplicity in deployment compared to complex webhook setups.

### Component Architecture

1.  **Google Drive Monitor (`google_drive_monitor.py`)**: Detects and downloads new video files (mp4, mov, avi, mkv) from a monitored Google Drive folder using OAuth 2.0. It tracks processed files to prevent reprocessing.
2.  **AI Caption Generator (`ai_caption_generator.py`)**: Generates platform-optimized captions using OpenAI GPT-4o-mini, analyzing video frames and audio (via OpenAI Whisper) to ensure contextually relevant and engaging content. It supports 5 configurable brand voice personality types.
3.  **Safe Multi-Platform Uploader (`safe_uploader.py`)**: Manages video uploads to various social media platforms through the Upload-Post.com API, incorporating shadowban prevention features such as daily posting limits, random delays, and posting history tracking.
4.  **Discord Bot (`discord_bot.py`)**: Serves as the primary user interface, providing commands for starting/stopping monitoring, checking status and history, modifying settings, and receiving real-time notifications.

### Configuration Management

The system supports two configuration modes: file-based (`config.json`) for traditional deployments and environment-based (`config_replit.py`) for Replit deployments using Secrets. This design ensures portability across different environments without code changes.

### Data Storage

Persistence is managed through file-based JSON files (`processed_files.json`, `posting_history.json`, `token.json`) for simplicity and portability, suitable for low-scale operations. Downloaded videos are temporarily stored and then cleaned up.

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