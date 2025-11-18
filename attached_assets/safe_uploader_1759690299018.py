"""
Safe Multi-Platform Uploader Module
Uploads videos with shadowban prevention features
"""

import os
import time
import random
import logging
import requests
from typing import Dict, List
from datetime import datetime, timedelta
import json


class SafeMultiPlatformUploader:
    """Upload videos to multiple platforms with safety features"""
    
    def __init__(self, config: Dict):
        """Initialize the uploader"""
        self.config = config
        self.api_key = config['upload_post']['api_key']
        self.base_url = config['upload_post']['base_url']
        self.enabled_platforms = config['platforms']['enabled']
        self.platform_settings = config['platforms']['platform_settings']
        
        self.history_file = os.path.join(config['storage']['logs_dir'], 'posting_history.json')
        self.logger = logging.getLogger('SafeMultiPlatformUploader')
        
        self.daily_limits = {
            'tiktok': 3,
            'youtube': 2,
            'twitter': 5,
            'instagram': 2
        }
    
    def _get_posting_history(self) -> Dict:
        """Get posting history from file"""
        try:
            if os.path.exists(self.history_file):
                with open(self.history_file, 'r') as f:
                    return json.load(f)
        except Exception as e:
            self.logger.error(f"Error reading posting history: {e}")
        
        return {'posts': []}
    
    def _save_posting_history(self, history: Dict):
        """Save posting history to file"""
        try:
            os.makedirs(os.path.dirname(self.history_file), exist_ok=True)
            with open(self.history_file, 'w') as f:
                json.dump(history, f, indent=2)
        except Exception as e:
            self.logger.error(f"Error saving posting history: {e}")
    
    def _get_posts_today(self, platform: str) -> int:
        """Get number of posts made today for a platform"""
        history = self._get_posting_history()
        today = datetime.now().date()
        
        count = 0
        for post in history.get('posts', []):
            post_date = datetime.fromisoformat(post['timestamp']).date()
            if post_date == today and platform in post.get('platforms', []):
                count += 1
        
        return count
    
    def _can_post_to_platform(self, platform: str) -> bool:
        """Check if we can post to a platform today"""
        posts_today = self._get_posts_today(platform)
        limit = self.daily_limits.get(platform, 10)
        
        can_post = posts_today < limit
        
        if not can_post:
            self.logger.warning(
                f"Daily limit reached for {platform}: {posts_today}/{limit}"
            )
        
        return can_post
    
    def _record_post(self, platforms: List[str], video_path: str, result: Dict):
        """Record a post in history"""
        history = self._get_posting_history()
        
        post_record = {
            'timestamp': datetime.now().isoformat(),
            'platforms': platforms,
            'video': os.path.basename(video_path),
            'success': result.get('success', False),
            'response': result.get('response', {})
        }
        
        history['posts'].append(post_record)
        
        if len(history['posts']) > 100:
            history['posts'] = history['posts'][-100:]
        
        self._save_posting_history(history)
    
    def _add_random_delay(self, base_seconds: int = 5):
        """Add a random delay to mimic human behavior"""
        delay = base_seconds + random.uniform(0, 10)
        self.logger.info(f"Adding random delay: {delay:.1f} seconds")
        time.sleep(delay)
    
    def upload_video(
        self,
        video_path: str,
        captions: Dict[str, str],
        username: str = 'aifunnymeme',
        platforms: List[str] = None
    ) -> Dict:
        """Upload video to multiple platforms with safety checks"""
        try:
            if not os.path.exists(video_path):
                self.logger.error(f"Video file not found: {video_path}")
                return {'success': False, 'error': 'Video file not found'}
            
            if platforms is None:
                platforms = self.enabled_platforms.copy()
            
            allowed_platforms = []
            skipped_platforms = []
            
            for platform in platforms:
                if self._can_post_to_platform(platform):
                    allowed_platforms.append(platform)
                else:
                    skipped_platforms.append(platform)
            
            if not allowed_platforms:
                self.logger.warning("All platforms have reached daily limits")
                return {
                    'success': False,
                    'error': 'Daily limits reached for all platforms',
                    'skipped_platforms': skipped_platforms
                }
            
            if skipped_platforms:
                self.logger.warning(f"Skipping platforms due to limits: {skipped_platforms}")
            
            self._add_random_delay()
            
            url = f"{self.base_url}/api/upload"
            headers = {'Authorization': f'Apikey {self.api_key}'}
            
            files = {'video': open(video_path, 'rb')}
            
            # Build data as list of tuples to support multiple values for platform[]
            universal_caption = next(iter(captions.values())) if captions else "Check out this video!"
            
            data = [
                ('user', username),
                ('title', universal_caption[:280])
            ]
            
            # Add all platforms
            for platform in allowed_platforms:
                data.append(('platform[]', platform))
            
            # Add platform-specific titles for each platform
            for platform in allowed_platforms:
                caption = captions.get(platform, universal_caption)
                
                if platform == 'tiktok':
                    data.append(('tiktok_title', caption[:2200]))
                elif platform == 'youtube':
                    data.append(('youtube_title', caption[:100]))
                    data.append(('youtube_description', caption))
                elif platform == 'x':
                    data.append(('x_title', caption[:280]))
                elif platform == 'instagram':
                    data.append(('instagram_title', caption[:2200]))
            
            self.logger.info(f"Uploading to platforms: {', '.join(allowed_platforms)}")
            
            response = requests.post(
                url,
                headers=headers,
                files=files,
                data=data,
                timeout=300
            )
            
            files['video'].close()
            
            if response.status_code != 200:
                self.logger.error(f"Upload failed with status {response.status_code}: {response.text}")
            
            response.raise_for_status()
            result_data = response.json()
            
            self.logger.info(f"Upload successful: {result_data}")
            
            result = {
                'success': True,
                'platforms': allowed_platforms,
                'skipped_platforms': skipped_platforms,
                'response': result_data
            }
            
            self._record_post(allowed_platforms, video_path, result)
            
            return result
            
        except requests.exceptions.RequestException as e:
            self.logger.error(f"Upload request failed: {e}")
            return {'success': False, 'error': str(e)}
        except Exception as e:
            self.logger.error(f"Unexpected error during upload: {e}")
            return {'success': False, 'error': str(e)}
        finally:
            try:
                if 'files' in locals() and 'video' in files:
                    files['video'].close()
            except:
                pass
    
    def get_daily_stats(self) -> Dict:
        """Get posting statistics for today"""
        stats = {}
        
        for platform in self.enabled_platforms:
            posts_today = self._get_posts_today(platform)
            limit = self.daily_limits.get(platform, 10)
            
            stats[platform] = {
                'posts_today': posts_today,
                'daily_limit': limit,
                'remaining': limit - posts_today,
                'can_post': posts_today < limit
            }
        
        return stats
    
    def get_posting_history(self, days: int = 7) -> List[Dict]:
        """Get posting history for the last N days"""
        history = self._get_posting_history()
        cutoff_date = datetime.now() - timedelta(days=days)
        
        recent_posts = [
            post for post in history.get('posts', [])
            if datetime.fromisoformat(post['timestamp']) > cutoff_date
        ]
        
        return recent_posts
