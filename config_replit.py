"""
Replit Configuration Module
Loads configuration from environment variables (Replit Secrets)
"""

import os
import json


def get_config_from_env():
    """Load configuration from environment variables (Replit Secrets)
    
    Returns:
        Configuration dictionary
    """
    config = {
        "google_drive": {
            "watch_folder_id": os.getenv('GOOGLE_DRIVE_FOLDER_ID'),
            "credentials_file": "config/credentials.json",
            "token_file": "config/token.json",
            "polling_interval_minutes": int(os.getenv('POLLING_INTERVAL', '5'))
        },
        "openai": {
            "api_key": os.getenv('OPENAI_API_KEY'),
            "model": "gpt-4o-mini"
        },
        "upload_post": {
            "api_key": os.getenv('UPLOAD_POST_API_KEY'),
            "base_url": "https://api.upload-post.com"
        },
        "discord": {
            "bot_token": os.getenv('DISCORD_BOT_TOKEN')
        },
        "platforms": {
            "enabled": ["tiktok", "youtube", "instagram", "x", "threads"],
            "usernames": {
                "tiktok": os.getenv('TIKTOK_USERNAME', ''),
                "youtube": os.getenv('YOUTUBE_USERNAME', ''),
                "x": os.getenv('TWITTER_USERNAME', ''),
                "instagram": os.getenv('INSTAGRAM_USERNAME', ''),
                "threads": os.getenv('THREADS_USERNAME', '')
            },
            "platform_settings": {
                "tiktok": {
                    "caption_style": "viral",
                    "max_length": 2200,
                    "hashtag_count": 5
                },
                "youtube": {
                    "caption_style": "informative",
                    "max_length": 5000,
                    "hashtag_count": 3
                },
                "x": {
                    "caption_style": "concise",
                    "max_length": 280,
                    "hashtag_count": 3
                },
                "instagram": {
                    "caption_style": "engaging",
                    "max_length": 2200,
                    "hashtag_count": 10
                },
                "threads": {
                    "caption_style": "concise",
                    "max_length": 500,
                    "hashtag_count": 3
                }
            }
        },
        "ai_caption": {
            "enabled": True,
            "auto_generate": True,
            "brand_voice": os.getenv('AI_BRAND_VOICE', 'energetic'),
            "fallback_caption": "Check out this amazing content! 🔥",
            "include_hashtags": True
        },
        "storage": {
            "downloads_dir": "downloads",
            "temp_dir": "temp",
            "logs_dir": "logs",
            "processed_files": "logs/processed_files.json"
        }
    }
    
    return config


def save_google_credentials_from_env():
    """Save Google credentials from environment variable to file"""
    import os
    import json
    
    creds_json = os.getenv('GOOGLE_CREDENTIALS_JSON')
    
    if not creds_json:
        return False
    
    try:
        os.makedirs('config', exist_ok=True)
        # Try to parse as JSON
        creds_data = json.loads(creds_json)
        with open('config/credentials.json', 'w') as f:
            json.dump(creds_data, f, indent=2)
        return True
    except json.JSONDecodeError as e:
        print(f"❌ Error: GOOGLE_CREDENTIALS_JSON is not valid JSON!")
        print(f"   Please ensure you copy the ENTIRE JSON object from the credentials file.")
        print(f"   It should start with {{ and end with }}")
        print(f"   Error details: {e}")
        return False
    except Exception as e:
        print(f"❌ Unexpected error saving credentials: {e}")
        return False
