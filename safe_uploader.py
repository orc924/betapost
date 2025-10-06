"""
Safe Multi-Platform Uploader Module
Uploads videos with shadowban prevention features
"""

import os
import time
import random
import logging
import requests
from typing import Dict, List, Optional
from datetime import datetime, timedelta
import json
from account_manager import AccountManager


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
        self.account_manager = AccountManager()
    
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
    
    def _can_post_to_platform(self, platform: str, username: Optional[str] = None) -> bool:
        """Check if we can post to a platform today based on account KPI"""
        if username:
            # Use account's KPI limit per platform
            account = self.account_manager.get_account(username)
            if account:
                kpi_limit = account.get('kpi_limit', 10)
                remaining = self.account_manager.get_remaining_posts(username)
                if isinstance(remaining, dict):
                    platform_remaining = remaining.get(platform, 0)
                    can_post = platform_remaining > 0
                    if not can_post:
                        posts_today = kpi_limit - platform_remaining if kpi_limit else 0
                        self.logger.warning(
                            f"Daily limit reached for {platform}: {posts_today}/{kpi_limit}"
                        )
                    return can_post
        
        # Fallback: no username provided (shouldn't happen)
        self.logger.warning(f"No username provided for platform check, allowing post")
        return True
    
    def _record_post(self, platforms: List[str], video_path: str, result: Dict, username: str = None, drive_file_id: str = None):
        """Record a post in history with drive_file_id for duplicate prevention"""
        history = self._get_posting_history()
        
        post_record = {
            'timestamp': datetime.now().isoformat(),
            'platforms': platforms,
            'video': os.path.basename(video_path),
            'username': username,  # Track which account posted
            'drive_file_id': drive_file_id,  # CRITICAL: For duplicate prevention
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
    
    def check_upload_status(self, request_id: str, max_attempts: int = 20, wait_seconds: int = 10) -> Dict:
        """Check status of a background upload using request_id
        
        Args:
            request_id: The request ID from the background upload
            max_attempts: Maximum number of status checks (default 20 = ~3 minutes)
            wait_seconds: Seconds to wait between checks
            
        Returns:
            Dict with status information including success/failure and platform URLs
        """
        url = f"{self.base_url}/api/uploadposts/status"
        headers = {'Authorization': f'Apikey {self.api_key}'}
        
        for attempt in range(max_attempts):
            try:
                self.logger.info(f"Checking upload status (attempt {attempt + 1}/{max_attempts})...")
                
                response = requests.get(
                    url,
                    headers=headers,
                    params={'request_id': request_id},
                    timeout=30
                )
                
                if response.status_code != 200:
                    self.logger.error(f"Status check failed: {response.status_code}")
                    return {'success': False, 'error': f'Status check failed: {response.status_code}'}
                
                status_data = response.json()
                self.logger.info(f"Status response: {status_data}")
                
                # Check if completed
                status = status_data.get('status', '').lower()
                
                if status == 'completed':
                    self.logger.info("Upload completed successfully!")
                    return {
                        'success': True,
                        'status': 'completed',
                        'results': status_data.get('results', {}),
                        'platform_urls': status_data.get('results', {})
                    }
                elif status == 'failed':
                    self.logger.error(f"Upload failed: {status_data.get('error', 'Unknown error')}")
                    return {
                        'success': False,
                        'status': 'failed',
                        'error': status_data.get('error', 'Upload failed')
                    }
                elif status in ['pending', 'processing', 'uploading']:
                    # Still processing, wait and retry
                    self.logger.info(f"Upload still {status}, waiting {wait_seconds} seconds...")
                    time.sleep(wait_seconds)
                    continue
                else:
                    # Unknown status
                    self.logger.warning(f"Unknown status: {status}")
                    time.sleep(wait_seconds)
                    continue
                    
            except Exception as e:
                self.logger.error(f"Error checking status: {e}")
                if attempt < max_attempts - 1:
                    time.sleep(wait_seconds)
                    continue
                return {'success': False, 'error': f'Status check error: {str(e)}'}
        
        # Timeout
        self.logger.error(f"Upload status check timed out after {max_attempts} attempts")
        return {
            'success': False,
            'error': f'Upload status check timed out after {max_attempts * wait_seconds} seconds'
        }
    
    def validate_file_assignment(self, drive_file_id: str, username: str, platforms: List[str] = None) -> Dict:
        """Validate that a file is correctly assigned to an account before posting
        
        This prevents cross-account posting errors and duplicates by checking BOTH queue AND posting history
        
        Args:
            drive_file_id: Google Drive file ID
            username: Expected account username
            platforms: Platforms to check for duplicates
            
        Returns:
            Dict with 'valid' (bool) and 'message' (str)
        """
        from scheduling_queue import SchedulingQueue
        queue = SchedulingQueue()
        
        # CRITICAL CHECK 1: Check queue for assignment conflicts
        assignment = queue.get_file_assignment(drive_file_id)
        
        if assignment:
            if assignment['username'] != username:
                return {
                    'valid': False, 
                    'message': f"File already assigned to {assignment['username']}, cannot post to {username}"
                }
            
            if assignment['status'] == 'posted':
                return {
                    'valid': False,
                    'message': f"File already posted for {username}"
                }
        
        # CRITICAL CHECK 2: Check posting history to prevent duplicate uploads
        # This catches cases where video was posted before but removed from queue
        # Check runs if drive_file_id provided AND platforms is not None (even if empty list)
        if drive_file_id and platforms is not None:
            history = self._get_posting_history()
            
            for post in history.get('posts', []):
                # First check: match by drive_file_id directly (NEW format with field)
                posted_file_id = post.get('drive_file_id')
                posted_username = post.get('username')
                
                # Legacy check: extract from response if not in new format
                if not posted_file_id:
                    post_response = post.get('response', {})
                    if isinstance(post_response, dict):
                        posted_file_id = post_response.get('drive_file_id') or post_response.get('file_id')
                        
                        # Check in results metadata
                        if not posted_file_id and 'results' in post_response:
                            for platform_result in post_response['results'].values():
                                if isinstance(platform_result, dict):
                                    metadata = platform_result.get('prevalidation_metadata', {})
                                    if metadata:
                                        posted_file_id = metadata.get('drive_file_id')
                                        if posted_file_id:
                                            break
                
                # If we found a match for this file and account, check platforms
                if posted_file_id == drive_file_id and posted_username == username and post.get('success'):
                    posted_platforms = post.get('platforms', [])
                    
                    # Check if there's platform overlap
                    if any(p in posted_platforms for p in platforms):
                        overlap = [p for p in platforms if p in posted_platforms]
                        return {
                            'valid': False,
                            'message': f"🚫 Video already posted to {', '.join(overlap)} for {username}. Preventing duplicate upload."
                        }
        
        return {'valid': True, 'message': f'File assignment valid for {username}'}
    
    def upload_video(
        self,
        video_path: str,
        captions: Dict[str, str],
        username: str = 'aifunnymeme',
        platforms: List[str] = None,
        drive_file_id: str = None,
        _accumulated_skipped: List[str] = None
    ) -> Dict:
        """Upload video to multiple platforms with safety checks, auto-retry, and platform fallback
        
        Args:
            _accumulated_skipped: Internal parameter to track skipped platforms across retries
        """
        try:
            if not os.path.exists(video_path):
                self.logger.error(f"Video file not found: {video_path}")
                return {'success': False, 'error': 'Video file not found'}
            
            # CRITICAL: Default platforms BEFORE validation so duplicate check works
            if platforms is None:
                platforms = self.enabled_platforms.copy()
            
            # Validate file assignment if drive_file_id provided - includes duplicate check
            if drive_file_id:
                validation = self.validate_file_assignment(drive_file_id, username, platforms)
                if not validation['valid']:
                    self.logger.error(f"File assignment validation failed: {validation['message']}")
                    return {
                        'success': False,
                        'error': f"Assignment validation failed: {validation['message']}",
                        'duplicate_prevented': True  # Flag to indicate this was a duplicate
                    }
                self.logger.info(f"File assignment validated: {validation['message']}")
            
            # Use accumulated skipped list from previous retries, or create new one
            if _accumulated_skipped is None:
                _accumulated_skipped = []
            
            allowed_platforms = []
            newly_skipped = []
            
            # Pre-upload platform validation with KPI check (only for platforms not already skipped)
            for platform in platforms:
                if platform not in _accumulated_skipped:
                    if self._can_post_to_platform(platform, username):
                        allowed_platforms.append(platform)
                    else:
                        self.logger.info(f"Pre-upload check: Platform '{platform}' at daily limit, skipping")
                        newly_skipped.append(platform)
            
            # Merge newly skipped with accumulated
            skipped_platforms = _accumulated_skipped + newly_skipped
            
            if not allowed_platforms:
                self.logger.warning("All platforms have reached daily limits - skipping upload entirely")
                return {
                    'success': False,
                    'error': 'Daily limits reached for all platforms',
                    'skipped_platforms': skipped_platforms,
                    'auto_skipped': True  # Flag indicating this was auto-skipped, not a hard failure
                }
            
            if skipped_platforms:
                self.logger.warning(f"Auto-excluded platforms at daily limit: {', '.join(skipped_platforms)}")
            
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
                elif platform == 'threads':
                    data.append(('threads_title', caption[:500]))
            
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
                
                # Handle rate limit errors (429) with auto-retry and platform fallback
                if response.status_code == 429:
                    failed_platform = None
                    try:
                        error_data = response.json()
                        failed_platform = error_data.get('platform', '')
                    except:
                        # If error response is not JSON, try to extract platform from text
                        self.logger.warning("429 error response is not JSON, attempting text parsing")
                        try:
                            error_text = response.text.lower()
                            for platform in allowed_platforms:
                                if platform in error_text:
                                    failed_platform = platform
                                    break
                        except:
                            pass
                    
                    if failed_platform and failed_platform in allowed_platforms:
                        self.logger.warning(
                            f"Platform '{failed_platform}' rate limited (429). Auto-retrying without it..."
                        )
                        
                        # Remove failed platform and add to skipped list
                        allowed_platforms.remove(failed_platform)
                        skipped_platforms.append(failed_platform)
                        
                        if allowed_platforms:
                            # Recursive retry with remaining platforms and accumulated skipped list
                            self.logger.info(f"Retrying upload with platforms: {', '.join(allowed_platforms)}")
                            return self.upload_video(
                                video_path=video_path,
                                captions=captions,
                                username=username,
                                platforms=allowed_platforms,
                                drive_file_id=drive_file_id,
                                _accumulated_skipped=skipped_platforms
                            )
                        else:
                            self.logger.error("All platforms rate limited, upload failed")
                            return {
                                'success': False,
                                'error': 'All platforms have reached their rate limits',
                                'skipped_platforms': skipped_platforms,
                                'auto_skipped': True
                            }
                    else:
                        # Couldn't determine which platform failed, log and continue to raise
                        self.logger.warning(f"429 error but couldn't determine failed platform: {response.text[:200]}")
            
            response.raise_for_status()
            result_data = response.json()
            
            self.logger.info(f"Upload API response: {result_data}")
            
            # Check if upload was moved to background (has request_id)
            request_id = result_data.get('request_id')
            
            if request_id:
                self.logger.info(f"Upload sent to background, checking status with request_id: {request_id}")
                
                # Poll for actual upload status
                status_result = self.check_upload_status(request_id)
                
                if not status_result.get('success'):
                    # Upload failed
                    self.logger.error(f"Background upload failed: {status_result.get('error')}")
                    return {
                        'success': False,
                        'error': status_result.get('error', 'Background upload failed'),
                        'platforms': allowed_platforms,
                        'skipped_platforms': skipped_platforms
                    }
                
                # Upload succeeded, use the results from status check
                result = {
                    'success': True,
                    'platforms': allowed_platforms,
                    'skipped_platforms': skipped_platforms,
                    'response': status_result.get('results', {}),
                    'platform_urls': status_result.get('platform_urls', {})
                }
            else:
                # Synchronous upload completed immediately
                # Extract platform URLs from results
                platform_urls = {}
                if 'results' in result_data:
                    platform_urls = result_data['results']
                
                result = {
                    'success': True,
                    'platforms': allowed_platforms,
                    'skipped_platforms': skipped_platforms,
                    'response': result_data,
                    'platform_urls': platform_urls
                }
            
            self._record_post(allowed_platforms, video_path, result, username, drive_file_id)
            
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
    
    def get_daily_stats(self, username: Optional[str] = None) -> Dict:
        """Get posting statistics for today (legacy - use AccountManager instead)"""
        stats = {}
        
        # Use account's KPI limit if username provided
        kpi_limit = 10
        if username:
            account = self.account_manager.get_account(username)
            if account:
                kpi_limit = account.get('kpi_limit', 10)
        
        for platform in self.enabled_platforms:
            posts_today = self._get_posts_today(platform)
            
            stats[platform] = {
                'posts_today': posts_today,
                'daily_limit': kpi_limit,
                'remaining': kpi_limit - posts_today,
                'can_post': posts_today < kpi_limit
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
