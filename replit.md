# Auto-Repost Tool V2: Multi-Account Automated Video Distribution

## Overview

This project is a multi-account automated video distribution system designed for content creators. It automates video posting across TikTok, YouTube, Instagram, X (Twitter), and Threads via the Upload-Post.com API. The system includes AI caption generation using OpenAI GPT-4o-mini and Whisper, a Discord bot for control, and automated video organization integrated with Google Drive. Its core purpose is to maximize social media reach and engagement by automating repetitive tasks, ensuring efficient content distribution, and providing flexible scheduling, KPI limits, per-post platform targeting, and immediate posting capabilities.

## User Preferences

Preferred communication style: Simple, everyday language.

## System Architecture

### Application Architecture

The system uses an event-driven monitoring pattern with scheduled polling, primarily controlled via a Discord bot. It initiates a processing pipeline from a Google Drive monitor for video detection, download, AI caption generation, and multi-platform upload. The Discord bot operates asynchronously, while the video processing pipeline is synchronous.

### Component Architecture

1.  **Google Drive Monitor**: Detects and downloads new video files from monitored Google Drive folders, including recursive subfolder scanning. It automatically schedules detected videos and moves successfully uploaded videos to a "Posted" subfolder.
2.  **AI Caption Generator**: Generates platform-optimized captions using OpenAI GPT-4o-mini and Whisper, supporting 5 configurable brand voice personality types and optional per-account call-to-action (CTA) messages.
3.  **Safe Multi-Platform Uploader**: Manages video uploads via the Upload-Post.com API, incorporating shadowban prevention (daily limits, random delays, history tracking). It includes Instagram-specific validation with `ffprobe` and automatic transcoding using `ffmpeg` for incompatible videos.
4.  **Discord Bot**: Serves as the primary user interface for commands (start/stop monitoring, status, history, settings) and real-time notifications. It supports multi-server deployments with complete account isolation using `discord_guild_id` for strict guild-based filtering. The bot provides dual-timezone support for scheduling and retry times, URL-encodes emojis in links, and offers CTA management commands.

### Configuration Management

The system supports `config.json` for file-based configuration and Replit Secrets (`config_replit.py`) for environment-based configuration.

### Data Storage

**PostgreSQL Database**: Used for persistent storage, including:
-   **Accounts**: Stores configurations, KPI limits, folder IDs, enabled platforms, optional CTAs, and `discord_guild_id` for server isolation.
-   **Scheduled Posts**: Manages the video scheduling queue with statuses and platform assignments.
-   **Posting History**: Records all posted videos, their status, and API responses.
-   **Rolling Metrics**: Tracks 24-hour post counts for KPI enforcement.
-   **Platform Upload Attempts**: Logs individual upload attempts for auditing and retry logic.

**File Storage**: Stores OAuth tokens (`token.json`) and temporary video downloads.

### Error Handling & Resilience

The system features an infinite retry system with smart rescheduling (up to 5 attempts, then 24-hour reschedule) and user-friendly error messages. It provides an `/errors` Discord command to view active platform failures and enhanced notifications with dual-timezone retry times. Per-platform tracking, platform-specific daily limits with smart rescheduling, and an auto-recovery system for stuck posts are also included. The system handles stale Google Drive file IDs by searching for filenames and updating the database.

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