# Auto-Repost Tool V2: Multi-Account Automated Video Distribution

## Overview

This project is a multi-account automated video distribution system for content creators. It automates video posting to TikTok, YouTube, Instagram, X (Twitter), and Threads via the Upload-Post.com API. Key features include AI caption generation using OpenAI GPT-4o-mini and Whisper, a Discord bot interface for control, and automated video organization. The system streamlines social media management with flexible scheduling, KPI limits, per-post platform targeting, and immediate posting, all integrated with Google Drive. The core purpose is to maximize social media reach and engagement for content creators by automating repetitive tasks and ensuring content is distributed efficiently across multiple platforms.

## User Preferences

Preferred communication style: Simple, everyday language.

## System Architecture

### Application Architecture

The system employs an event-driven monitoring pattern with scheduled polling, primarily controlled via a Discord bot UI. A Google Drive monitor initiates a processing pipeline for video detection, download, AI caption generation, and multi-platform upload. The Discord bot uses an async/await pattern, while the video processing pipeline is synchronous. This polling approach was chosen for its deployment simplicity over complex webhook setups.

### Component Architecture

1.  **Google Drive Monitor**: Detects and downloads new video files from monitored Google Drive folders, including recursive subfolder scanning. It excludes "Posted" folders and moves successfully uploaded videos to a "Posted" subfolder.
2.  **AI Caption Generator**: Creates platform-optimized captions using OpenAI GPT-4o-mini and Whisper, supporting 5 configurable brand voice personality types.
3.  **Safe Multi-Platform Uploader**: Manages video uploads via the Upload-Post.com API, incorporating shadowban prevention (daily limits, random delays, history tracking). It includes Instagram-specific validation with `ffprobe` and automatic transcoding to 1080x1920 using `ffmpeg` for incompatible videos, providing detailed skip reasons for users.
4.  **Discord Bot**: The primary user interface for commands (start/stop monitoring, status, history, settings) and real-time notifications.

### Configuration Management

The system supports file-based (`config.json`) and environment-based (`config_replit.py` using Replit Secrets) configurations for portability.

### Data Storage

**PostgreSQL Database**: Serves as the primary persistent storage, ensuring data consistency across deployments. It includes tables for:
-   **Accounts**: Stores account configurations (username, Upload-Post profile name mapping, KPI limits, folder IDs, enabled platforms). The `uploadpost_profile_name` field maps bot usernames to actual Upload-Post.com profiles, ensuring videos post to the correct social media accounts.
-   **Scheduled Posts**: Manages the video scheduling queue with file IDs, timestamps, status (pending/processing/posted/partial/failed), and platform assignments.
-   **Posting History**: Records all posted videos with timestamps, platforms, success status, and API responses.
-   **Rolling Metrics**: Tracks 24-hour post counts per account/platform for KPI enforcement.
-   **Platform Upload Attempts**: Logs individual upload attempts per platform with success/failure, errors, URLs, and attempt numbers for auditing and retry logic.

**File Storage**: OAuth tokens (`token.json`) and temporary video downloads are stored as files.

### Error Handling & Resilience

The system includes retry logic with exponential backoff for Google Drive and Upload-Post API calls. It's designed for graceful degradation, allowing operations to continue despite individual platform upload or video processing failures. Per-platform tracking includes a smart retry system with Upload-Post API verification before retrying (prevents wasting retries on disconnected platforms). Duplicate detection prevents scheduling the same video twice. Cross-account collision prevention ensures a minimum 5-minute gap between posts from different accounts.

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