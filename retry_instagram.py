#!/usr/bin/env python3
"""Retry Instagram upload for failed video"""
import sys
sys.path.insert(0, '.')

from google_drive_monitor import GoogleDriveMonitor
from ai_caption_generator import AICaptionGenerator
from safe_uploader import SafeMultiPlatformUploader
from config_replit import get_config_from_env
import os

# Initialize components
config = get_config_from_env()
drive_monitor = GoogleDriveMonitor(config)
caption_gen = AICaptionGenerator(config)
uploader = SafeMultiPlatformUploader(config)

# Download video
file_id = "1GmDIvpppw4YUBrBSh55VGhe11gcngdiJ"
video_path = "downloads/2.mp4"

print(f"📥 Downloading video from Google Drive...")
success = drive_monitor.download_video(file_id, video_path)

if not success:
    print("❌ Failed to download video")
    sys.exit(1)

print("✅ Video downloaded successfully")

# Generate caption
print("🧠 Generating AI caption...")
captions = caption_gen.generate_all_platform_captions(video_path)
print(f"✅ Caption generated: {captions.get('instagram', 'N/A')[:100]}...")

# Upload to Instagram only
print("📤 Uploading to Instagram with validation & transcoding...")
result = uploader.upload_video(
    video_path=video_path,
    captions=captions,
    username='aifunnymeme',
    platforms=['instagram'],
    drive_file_id=file_id
)

if result['success']:
    print("✅ Upload successful!")
    if 'platform_urls' in result:
        for platform, data in result['platform_urls'].items():
            url = data.get('url') if isinstance(data, dict) else data
            print(f"🔗 {platform.upper()}: {url}")
    
    if result.get('skipped_platforms'):
        print(f"⚠️ Skipped platforms: {', '.join(result['skipped_platforms'])}")
        if 'skip_reasons' in result:
            for platform, reason in result['skip_reasons'].items():
                print(f"   - {platform}: {reason}")
else:
    print(f"❌ Upload failed: {result.get('error', 'Unknown error')}")
    if result.get('skipped_platforms'):
        print(f"⚠️ Skipped platforms: {', '.join(result['skipped_platforms'])}")
        if 'skip_reasons' in result:
            for platform, reason in result['skip_reasons'].items():
                print(f"   - {platform}: {reason}")

# Cleanup
try:
    os.remove(video_path)
    print("🧹 Cleaned up temporary file")
except:
    pass

print("\n✨ Done!")
