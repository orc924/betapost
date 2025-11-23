"""
Safe Multi-Platform Uploader Module
Uploads videos with shadowban prevention features
"""

import os
import time
import random
import logging
import requests
import subprocess
import json
import tempfile
from typing import Dict, List, Optional
from datetime import datetime, timedelta
from account_manager import AccountManager
from database import SessionLocal, PostingHistory, Account
from database.models import PlatformUploadAttempt, ScheduledPost
from sqlalchemy.exc import SQLAlchemyError


class SafeMultiPlatformUploader:
    """Upload videos to multiple platforms with safety features"""
    
    def __init__(self, config: Dict):
        """Initialize the uploader"""
        self.config = config
        self.api_key = config['upload_post']['api_key']
        self.base_url = config['upload_post']['base_url']
        self.enabled_platforms = config['platforms']['enabled']
        self.platform_settings = config['platforms']['platform_settings']
        
        self.logger = logging.getLogger('SafeMultiPlatformUploader')
        self.account_manager = AccountManager()
    
    def _normalize_error(self, platform: str, raw_error_reason: str) -> Dict:
        """
        Normalize raw API error messages to user-friendly messages.
        
        Args:
            platform: Platform name (tiktok, youtube, instagram, x, threads)
            raw_error_reason: Raw error message from API
            
        Returns:
            Dict with:
            - code: Error code/category
            - user_message: User-friendly error message
            - action: Suggested action (auto_retry, manual_fix, contact_support)
        """
        if not raw_error_reason:
            return {
                'code': 'unknown',
                'user_message': 'Unknown error occurred',
                'action': 'auto_retry'
            }
        
        error_lower = raw_error_reason.lower()
        
        # TikTok-specific errors
        if platform == 'tiktok':
            if 'spam_risk_too_many_posts' in error_lower or 'too many posts' in error_lower:
                return {
                    'code': 'daily_limit',
                    'user_message': 'TikTok daily limit: Too many posts in 24h via API',
                    'action': 'auto_retry'
                }
            elif 'video already exists' in error_lower or 'duplicate' in error_lower:
                return {
                    'code': 'duplicate',
                    'user_message': 'Video already posted to TikTok',
                    'action': 'manual_fix'
                }
        
        # YouTube-specific errors
        elif platform == 'youtube':
            if 'daily upload limit' in error_lower or 'upload limit exceeded' in error_lower:
                return {
                    'code': 'daily_limit',
                    'user_message': 'YouTube daily upload limit reached',
                    'action': 'auto_retry'
                }
            elif 'quota exceeded' in error_lower:
                return {
                    'code': 'quota_exceeded',
                    'user_message': 'YouTube API quota exceeded',
                    'action': 'auto_retry'
                }
        
        # Instagram-specific errors
        elif platform == 'instagram':
            if 'aspect ratio' in error_lower or 'invalid video' in error_lower:
                return {
                    'code': 'invalid_video',
                    'user_message': 'Video format incompatible with Instagram',
                    'action': 'manual_fix'
                }
            elif 'spam' in error_lower or 'rate limit' in error_lower:
                return {
                    'code': 'rate_limit',
                    'user_message': 'Instagram rate limit: Too many posts too quickly',
                    'action': 'auto_retry'
                }
        
        # Generic API/network errors (all platforms)
        if '502' in error_lower or '503' in error_lower or 'bad gateway' in error_lower:
            return {
                'code': 'api_unavailable',
                'user_message': 'Upload-Post API temporarily unavailable',
                'action': 'auto_retry'
            }
        elif '400' in error_lower or 'bad request' in error_lower:
            return {
                'code': 'profile_error',
                'user_message': f'{platform.title()} profile not found or disconnected in Upload-Post.com - check dashboard',
                'action': 'manual_fix'
            }
        elif 'timeout' in error_lower or 'timed out' in error_lower:
            return {
                'code': 'timeout',
                'user_message': 'Upload timeout - will retry automatically',
                'action': 'auto_retry'
            }
        elif 'network error' in error_lower or 'connection' in error_lower:
            return {
                'code': 'network_error',
                'user_message': 'Network connection issue - will retry',
                'action': 'auto_retry'
            }
        elif 'authentication' in error_lower or 'auth' in error_lower or 'unauthorized' in error_lower:
            return {
                'code': 'auth_error',
                'user_message': f'{platform.title()} account needs re-authentication',
                'action': 'manual_fix'
            }
        
        # Default: return raw error with auto_retry
        return {
            'code': 'unknown',
            'user_message': raw_error_reason[:100],  # Truncate long errors
            'action': 'auto_retry'
        }
    
    def validate_uploadpost_profile(self, username: str) -> Dict:
        """Validate that Upload-Post profile exists and return its status
        
        Args:
            username: Bot account username to check
            
        Returns:
            Dict with 'valid' (bool), 'profile_name' (str), 'error' (str), 'platforms' (list)
        """
        try:
            account = self.account_manager.get_account(username)
            if not account:
                return {
                    'valid': False,
                    'profile_name': None,
                    'error': f'Account {username} not found in database',
                    'platforms': []
                }
            
            uploadpost_profile = account.get('uploadpost_profile_name') or username
            
            url = f"{self.base_url}/api/uploadposts/users"
            headers = {'Authorization': f'Apikey {self.api_key}'}
            
            response = requests.get(url, headers=headers, timeout=30)
            
            if response.status_code != 200:
                return {
                    'valid': False,
                    'profile_name': uploadpost_profile,
                    'error': f'Upload-Post API error: {response.status_code}',
                    'platforms': []
                }
            
            data = response.json()
            profiles_list = data.get('profiles', [])
            
            for profile in profiles_list:
                if profile.get('username') == uploadpost_profile:
                    connected = []
                    social_accounts = profile.get('social_accounts', {})
                    
                    for platform in ['tiktok', 'youtube', 'instagram', 'x', 'threads']:
                        platform_data = social_accounts.get(platform)
                        if platform_data and platform_data != "":
                            connected.append(platform)
                    
                    return {
                        'valid': True,
                        'profile_name': uploadpost_profile,
                        'error': None,
                        'platforms': connected
                    }
            
            return {
                'valid': False,
                'profile_name': uploadpost_profile,
                'error': f'Upload-Post profile "{uploadpost_profile}" not found in Upload-Post.com dashboard',
                'platforms': []
            }
                
        except Exception as e:
            return {
                'valid': False,
                'profile_name': None,
                'error': f'Validation error: {str(e)}',
                'platforms': []
            }
    
    def get_connected_platforms(self, username: str) -> List[str]:
        """Query Upload-Post API to get actually connected platforms for an account
        
        Args:
            username: Bot account username to check
            
        Returns:
            List of connected platform names (e.g., ['tiktok', 'youtube', 'instagram', 'x', 'threads'])
        """
        try:
            # CRITICAL FIX: Get Upload-Post profile name from account configuration
            account = self.account_manager.get_account(username)
            if not account:
                self.logger.warning(f"Account {username} not found in database")
                return []
            
            # Use Upload-Post profile name if configured, otherwise fall back to username
            uploadpost_profile = account.get('uploadpost_profile_name') or username
            if account.get('uploadpost_profile_name'):
                self.logger.info(f"Using Upload-Post profile '{uploadpost_profile}' for bot account '{username}'")
            else:
                self.logger.warning(f"No Upload-Post profile configured for '{username}', using username as fallback")
            
            url = f"{self.base_url}/api/uploadposts/users"
            headers = {'Authorization': f'Apikey {self.api_key}'}
            
            response = requests.get(url, headers=headers, timeout=30)
            
            if response.status_code == 200:
                data = response.json()
                profiles_list = data.get('profiles', [])
                
                # Find the profile matching the Upload-Post profile name
                for profile in profiles_list:
                    if profile.get('username') == uploadpost_profile:
                        # Get connected platforms from the profile
                        connected = []
                        social_accounts = profile.get('social_accounts', {})
                        
                        # Check each platform
                        for platform in ['tiktok', 'youtube', 'instagram', 'x', 'threads']:
                            platform_data = social_accounts.get(platform)
                            if platform_data and platform_data != "":
                                connected.append(platform)
                        
                        self.logger.info(f"Found connected platforms for Upload-Post profile '{uploadpost_profile}': {connected}")
                        return connected
                
                self.logger.warning(f"Upload-Post profile '{uploadpost_profile}' not found in Upload-Post API")
                return []
            else:
                self.logger.error(f"Failed to get profiles: {response.status_code}")
                return []
                
        except Exception as e:
            self.logger.error(f"Error getting connected platforms for {username}: {e}")
            return []
    
    def _get_posting_history(self) -> Dict:
        """Get posting history from database"""
        try:
            with SessionLocal() as session:
                history_entries = session.query(PostingHistory).join(Account).all()
                
                posts = []
                for entry in history_entries:
                    posts.append({
                        'timestamp': entry.timestamp.isoformat(),
                        'platforms': entry.platforms or [],
                        'video': entry.video_filename,
                        'username': entry.account.username,
                        'drive_file_id': entry.drive_file_id,
                        'success': entry.success,
                        'response': entry.response or {}
                    })
                
                return {'posts': posts}
        except SQLAlchemyError as e:
            self.logger.error(f"Error reading posting history from database: {e}")
            return {'posts': []}
    
    def _save_posting_history(self, history: Dict):
        """No-op: Database saves are handled per operation with transactions"""
        pass
    
    def _get_posts_today(self, platform: str) -> int:
        """Get number of posts made today for a platform"""
        try:
            with SessionLocal() as session:
                today = datetime.now().date()
                today_start = datetime.combine(today, datetime.min.time())
                today_end = today_start + timedelta(days=1)
                
                count = session.query(PostingHistory).filter(
                    PostingHistory.timestamp >= today_start,
                    PostingHistory.timestamp < today_end,
                    PostingHistory.platforms.contains([platform])
                ).count()
                
                return count
        except SQLAlchemyError as e:
            self.logger.error(f"Error getting posts today: {e}")
            return 0
    
    def _can_post_to_platform(self, platform: str, username: Optional[str] = None) -> bool:
        """Check if we can post to a platform today based on account KPI"""
        if username:
            account = self.account_manager.get_account(username)
            if account:
                remaining = self.account_manager.get_remaining_posts(username)
                if isinstance(remaining, dict):
                    platform_remaining = remaining.get(platform, 0)
                    
                    # None means unlimited for this platform
                    if platform_remaining is None:
                        return True
                    
                    can_post = platform_remaining > 0
                    if not can_post:
                        platform_limit = self.account_manager.get_platform_limit(account, platform)
                        posts_today = platform_limit - platform_remaining if platform_limit else 0
                        self.logger.warning(
                            f"Daily limit reached for {platform}: {posts_today}/{platform_limit}"
                        )
                    return can_post
        
        self.logger.warning(f"No username provided for platform check, allowing post")
        return True
    
    def _log_platform_attempt(
        self,
        account_id: str,
        platforms: List[str],
        video_path: str,
        result: Dict,
        drive_file_id: str = None,
        scheduled_post_id: str = None
    ) -> Dict:
        """Log per-platform upload attempts to platform_upload_attempts table
        
        Args:
            account_id: UUID of the account
            platforms: List of platforms that were attempted
            video_path: Path to the video file
            result: Upload result dictionary with platform outcomes
            drive_file_id: Google Drive file ID
            scheduled_post_id: UUID of the scheduled post (if available)
            
        Returns:
            Dict with 'successful_platforms' (list), 'failed_platforms' (list with reasons)
        """
        try:
            with SessionLocal() as session:
                upload_date = datetime.now()
                
                if scheduled_post_id:
                    scheduled_post = session.query(ScheduledPost).filter(
                        ScheduledPost.id == scheduled_post_id
                    ).first()
                    if scheduled_post is not None and scheduled_post.scheduled_at is not None:
                        upload_date = scheduled_post.scheduled_at
                
                successful_platforms = []
                failed_platforms = []
                
                response_data = result.get('response', {})
                results = response_data.get('results', [])
                
                platform_outcomes = {}
                
                if isinstance(results, list):
                    for platform_result in results:
                        if isinstance(platform_result, dict):
                            platform = platform_result.get('platform')
                            if platform:
                                platform_outcomes[platform] = platform_result
                elif isinstance(results, dict):
                    platform_outcomes = results
                
                filename = os.path.basename(video_path)
                
                for platform in platforms:
                    platform_data = platform_outcomes.get(platform, {})
                    
                    if isinstance(platform_data, dict):
                        success = platform_data.get('success', False)
                        error_message = platform_data.get('error_message') or platform_data.get('error')
                        post_url = platform_data.get('post_url') or platform_data.get('url')
                        post_id = platform_data.get('platform_post_id') or platform_data.get('post_id')
                    else:
                        success = False
                        error_message = f"No result data for {platform}"
                        post_url = None
                        post_id = None
                    
                    existing_attempts = session.query(PlatformUploadAttempt).filter(
                        PlatformUploadAttempt.account_id == account_id,
                        PlatformUploadAttempt.drive_file_id == drive_file_id,
                        PlatformUploadAttempt.platform == platform
                    ).count()
                    
                    attempt_number = existing_attempts + 1
                    
                    platform_attempt = PlatformUploadAttempt(
                        account_id=account_id,
                        scheduled_post_id=scheduled_post_id,
                        drive_file_id=drive_file_id or '',
                        filename=filename,
                        upload_date=upload_date,
                        platform=platform,
                        attempt_number=attempt_number,
                        timestamp=datetime.now(),
                        success=success,
                        error_reason=error_message,
                        post_url=post_url,
                        post_id=post_id,
                        response_data=platform_data if isinstance(platform_data, dict) else {}
                    )
                    
                    session.add(platform_attempt)
                    
                    if success:
                        successful_platforms.append(platform)
                        self.logger.info(f"✅ {platform}: Success (attempt #{attempt_number}) - {post_url}")
                    else:
                        failed_platforms.append({
                            'platform': platform,
                            'error': error_message,
                            'attempt': attempt_number
                        })
                        self.logger.warning(f"❌ {platform}: Failed (attempt #{attempt_number}) - {error_message}")
                
                session.commit()
                
                self.logger.info(f"Logged {len(platforms)} platform attempts: {len(successful_platforms)} successful, {len(failed_platforms)} failed")
                
                # Build platform_results dict with URLs we just saved to database
                platform_results = {}
                
                for platform in successful_platforms:
                    # Get the URL we just saved to database
                    latest_attempt = session.query(PlatformUploadAttempt).filter(
                        PlatformUploadAttempt.account_id == account_id,
                        PlatformUploadAttempt.drive_file_id == drive_file_id,
                        PlatformUploadAttempt.platform == platform
                    ).order_by(PlatformUploadAttempt.timestamp.desc()).first()
                    
                    platform_results[platform] = {
                        'success': True,
                        'url': latest_attempt.post_url if latest_attempt and latest_attempt.post_url else '',
                        'error': None
                    }
                
                for failed in failed_platforms:
                    platform_results[failed['platform']] = {
                        'success': False,
                        'url': None,
                        'error': failed.get('error', 'Unknown error')
                    }
                
                return {
                    'successful_platforms': successful_platforms,
                    'failed_platforms': failed_platforms,
                    'platform_results': platform_results  # NEW: Include actual URLs from database
                }
                
        except SQLAlchemyError as e:
            self.logger.error(f"Error logging platform attempts: {e}")
            return {
                'successful_platforms': [],
                'failed_platforms': []
            }
    
    def _record_post(self, platforms: List[str], video_path: str, result: Dict, username: str = None, drive_file_id: str = None, scheduled_post_id: str = None) -> Dict:
        """Record a post in history with drive_file_id for duplicate prevention
        
        Returns:
            Dict with 'successful_platforms' (list), 'failed_platforms' (list), 'platform_results' (dict)
        """
        try:
            with SessionLocal() as session:
                account = session.query(Account).filter(Account.username == username).first()
                
                if not account:
                    self.logger.error(f"Account {username} not found, cannot record post")
                    return {
                        'successful_platforms': [],
                        'failed_platforms': [],
                        'platform_results': {}
                    }
                
                platform_tracking = self._log_platform_attempt(
                    account_id=str(account.id),
                    platforms=platforms,
                    video_path=video_path,
                    result=result,
                    drive_file_id=drive_file_id,
                    scheduled_post_id=scheduled_post_id
                )
                
                successful_platforms = platform_tracking.get('successful_platforms', [])
                failed_platforms = platform_tracking.get('failed_platforms', [])
                platform_results = platform_tracking.get('platform_results', {})  # Use URLs from _log_platform_attempt!
                
                if successful_platforms:
                    overall_success = True
                elif not successful_platforms and not failed_platforms:
                    overall_success = False
                else:
                    overall_success = len(successful_platforms) > 0
                
                post_record = PostingHistory(
                    account_id=account.id,
                    timestamp=datetime.now(),
                    platforms=platforms,
                    video_filename=os.path.basename(video_path),
                    drive_file_id=drive_file_id,
                    success=overall_success,
                    response=result.get('response', {})
                )
                
                session.add(post_record)
                session.commit()
                
                if len(successful_platforms) == len(platforms):
                    self.logger.info(f"✅ Full success for {username}: All {len(platforms)} platforms posted")
                elif successful_platforms:
                    self.logger.warning(f"⚠️ Partial success for {username}: {len(successful_platforms)}/{len(platforms)} platforms posted")
                else:
                    self.logger.error(f"❌ Complete failure for {username}: 0/{len(platforms)} platforms posted")
                
                # Use platform_results directly from _log_platform_attempt (already has correct URLs from database)
                return {
                    'successful_platforms': successful_platforms,
                    'failed_platforms': failed_platforms,
                    'platform_results': platform_results  # URLs already extracted correctly by _log_platform_attempt
                }
                
        except SQLAlchemyError as e:
            self.logger.error(f"Error recording post in database: {e}")
            return {
                'successful_platforms': [],
                'failed_platforms': [],
                'platform_results': {}
            }
    
    def _add_random_delay(self, base_seconds: int = 5):
        """Add a random delay to mimic human behavior"""
        delay = base_seconds + random.uniform(0, 10)
        self.logger.info(f"Adding random delay: {delay:.1f} seconds")
        time.sleep(delay)
    
    def validate_video_for_instagram(self, video_path: str) -> Dict:
        """Validate video against Instagram requirements using ffprobe
        
        Instagram Requirements:
        - Minimum width: 720px (for 9:16 aspect ratio)
        - Maximum width: 1080px recommended
        - FPS: ≤60fps
        - Codecs: H.264 video, AAC audio
        - Aspect ratio: 9:16 (with ±5% tolerance)
        - Max duration: 60 seconds for feed, 90 for reels
        
        Returns:
            Dict with 'valid' (bool), 'metadata' (dict), 'error' (str), 'fixable' (bool)
        """
        try:
            cmd = [
                'ffprobe',
                '-v', 'quiet',
                '-print_format', 'json',
                '-show_format',
                '-show_streams',
                video_path
            ]
            
            self.logger.info(f"Running ffprobe on {video_path}")
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            
            if result.returncode != 0:
                return {
                    'valid': False,
                    'metadata': {},
                    'error': f'ffprobe failed: {result.stderr}',
                    'fixable': False
                }
            
            probe_data = json.loads(result.stdout)
            
            video_stream = None
            audio_stream = None
            
            for stream in probe_data.get('streams', []):
                if stream.get('codec_type') == 'video' and not video_stream:
                    video_stream = stream
                elif stream.get('codec_type') == 'audio' and not audio_stream:
                    audio_stream = stream
            
            if not video_stream:
                return {
                    'valid': False,
                    'metadata': {},
                    'error': 'No video stream found',
                    'fixable': False
                }
            
            width = int(video_stream.get('width', 0))
            height = int(video_stream.get('height', 0))
            codec = video_stream.get('codec_name', '')
            fps_str = video_stream.get('r_frame_rate', '30/1')
            
            try:
                fps_parts = fps_str.split('/')
                fps = float(fps_parts[0]) / float(fps_parts[1]) if len(fps_parts) == 2 else float(fps_parts[0])
            except:
                fps = 30.0
            
            duration = float(probe_data.get('format', {}).get('duration', 0))
            
            audio_codec = audio_stream.get('codec_name', '') if audio_stream else 'none'
            
            metadata = {
                'width': width,
                'height': height,
                'video_codec': codec,
                'audio_codec': audio_codec,
                'fps': fps,
                'duration': duration,
                'aspect_ratio': f"{width}:{height}"
            }
            
            self.logger.info(f"Video metadata: {metadata}")
            
            if width == 0 or height == 0:
                return {
                    'valid': False,
                    'metadata': metadata,
                    'error': 'Invalid video dimensions',
                    'fixable': False
                }
            
            aspect_ratio = width / height
            target_aspect = 9 / 16
            aspect_diff = abs(aspect_ratio - target_aspect) / target_aspect
            
            errors = []
            fixable = True
            
            if aspect_diff > 0.05:
                errors.append(f'Aspect ratio {width}:{height} is not 9:16 (tolerance ±5%)')
                fixable = False
            
            if width < 720:
                errors.append(f'Width {width}px is below Instagram minimum of 720px')
            
            if fps > 60:
                errors.append(f'FPS {fps:.1f} exceeds Instagram maximum of 60fps')
            
            if duration > 90:
                errors.append(f'Duration {duration:.1f}s exceeds Instagram maximum of 90s')
                fixable = False
            
            if codec.lower() not in ['h264', 'avc']:
                errors.append(f'Video codec {codec} is not H.264')
            
            if audio_stream and audio_codec.lower() not in ['aac', 'mp3']:
                errors.append(f'Audio codec {audio_codec} is not AAC')
            
            if errors:
                return {
                    'valid': False,
                    'metadata': metadata,
                    'error': '; '.join(errors),
                    'fixable': fixable
                }
            
            return {
                'valid': True,
                'metadata': metadata,
                'error': '',
                'fixable': True
            }
            
        except subprocess.TimeoutExpired:
            return {
                'valid': False,
                'metadata': {},
                'error': 'ffprobe timeout',
                'fixable': False
            }
        except Exception as e:
            self.logger.error(f"Error validating video: {e}")
            return {
                'valid': False,
                'metadata': {},
                'error': f'Validation error: {str(e)}',
                'fixable': False
            }
    
    def transcode_for_instagram(self, video_path: str, output_path: str = None) -> Dict:
        """Transcode video to Instagram specifications using ffmpeg
        
        Target specs:
        - Resolution: 1080x1920 (9:16)
        - FPS: 30fps
        - Video codec: H.264
        - Audio codec: AAC
        - Scale and pad to maintain aspect ratio
        
        Returns:
            Dict with 'success' (bool), 'path' (str), 'error' (str)
        """
        try:
            if output_path is None:
                temp_dir = tempfile.gettempdir()
                temp_file = tempfile.NamedTemporaryFile(
                    suffix='_instagram.mp4',
                    dir=temp_dir,
                    delete=False
                )
                output_path = temp_file.name
                temp_file.close()
            
            self.logger.info(f"Transcoding {video_path} for Instagram -> {output_path}")
            
            cmd = [
                'ffmpeg',
                '-i', video_path,
                '-vf', 'scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black',
                '-c:v', 'libx264',
                '-preset', 'fast',
                '-crf', '23',
                '-r', '30',
                '-c:a', 'aac',
                '-b:a', '128k',
                '-ar', '44100',
                '-movflags', '+faststart',
                '-y',
                output_path
            ]
            
            self.logger.info(f"Running ffmpeg command: {' '.join(cmd)}")
            
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=300
            )
            
            if result.returncode != 0:
                error_msg = result.stderr[-500:] if result.stderr else 'Unknown ffmpeg error'
                self.logger.error(f"ffmpeg failed: {error_msg}")
                
                if os.path.exists(output_path):
                    try:
                        os.remove(output_path)
                    except:
                        pass
                
                return {
                    'success': False,
                    'path': '',
                    'error': f'Transcoding failed: {error_msg}'
                }
            
            if not os.path.exists(output_path):
                return {
                    'success': False,
                    'path': '',
                    'error': 'Transcoded file not created'
                }
            
            file_size = os.path.getsize(output_path)
            self.logger.info(f"Transcoding successful! Output: {output_path} ({file_size} bytes)")
            
            return {
                'success': True,
                'path': output_path,
                'error': ''
            }
            
        except subprocess.TimeoutExpired:
            if output_path and os.path.exists(output_path):
                try:
                    os.remove(output_path)
                except:
                    pass
            
            return {
                'success': False,
                'path': '',
                'error': 'Transcoding timeout (>5 minutes)'
            }
        except Exception as e:
            self.logger.error(f"Error transcoding video: {e}")
            
            if output_path and os.path.exists(output_path):
                try:
                    os.remove(output_path)
                except:
                    pass
            
            return {
                'success': False,
                'path': '',
                'error': f'Transcoding error: {str(e)}'
            }
    
    def check_upload_status(self, request_id: str, max_attempts: int = 30, wait_seconds: int = 15) -> Dict:
        """Check status of a background upload using request_id
        
        Args:
            request_id: The request ID from the background upload
            max_attempts: Maximum number of status checks (default 30 = ~7.5 minutes for TikTok)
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
                
                status = status_data.get('status', '').lower()
                
                if status == 'completed':
                    self.logger.info("Upload completed successfully!")
                    
                    # Convert results array to platform_urls dictionary
                    from urllib.parse import quote
                    results = status_data.get('results', [])
                    platform_urls = {}
                    if isinstance(results, list):
                        for platform_result in results:
                            if isinstance(platform_result, dict):
                                platform = platform_result.get('platform')
                                url = platform_result.get('post_url')
                                if platform and url:
                                    # URL-encode the URL to handle spaces in usernames (e.g., TikTok display names)
                                    url_encoded = quote(url, safe=':/?#[]@!$&\'()*+,;=')
                                    platform_urls[platform] = {'url': url_encoded}
                    
                    return {
                        'success': True,
                        'status': 'completed',
                        'results': results,
                        'platform_urls': platform_urls
                    }
                elif status == 'failed':
                    self.logger.error(f"Upload failed: {status_data.get('error', 'Unknown error')}")
                    return {
                        'success': False,
                        'status': 'failed',
                        'error': status_data.get('error', 'Upload failed')
                    }
                elif status in ['pending', 'processing', 'uploading']:
                    self.logger.info(f"Upload still {status}, waiting {wait_seconds} seconds...")
                    time.sleep(wait_seconds)
                    continue
                else:
                    self.logger.warning(f"Unknown status: {status}")
                    time.sleep(wait_seconds)
                    continue
                    
            except Exception as e:
                self.logger.error(f"Error checking status: {e}")
                if attempt < max_attempts - 1:
                    time.sleep(wait_seconds)
                    continue
                return {'success': False, 'error': f'Status check error: {str(e)}'}
        
        self.logger.error(f"Upload status check timed out after {max_attempts} attempts")
        return {
            'success': False,
            'error': f'Upload status check timed out after {max_attempts * wait_seconds} seconds'
        }
    
    def validate_file_assignment(self, drive_file_id: str, username: str, platforms: List[str] = None) -> Dict:
        """Validate that THIS ACCOUNT hasn't already posted this file
        
        CRITICAL: Multiple accounts CAN post the same video - we only check for same-account duplicates!
        
        Args:
            drive_file_id: Google Drive file ID
            username: Account username to check
            platforms: Platforms to check for duplicates
            
        Returns:
            Dict with 'valid' (bool), 'message' (str), 'allowed_platforms' (list)
        """
        if drive_file_id and platforms is not None:
            try:
                with SessionLocal() as session:
                    account = session.query(Account).filter(Account.username == username).first()
                    
                    if not account:
                        return {'valid': True, 'message': f'File assignment valid for {username}', 'allowed_platforms': platforms}
                    
                    already_successful_platforms = session.query(PlatformUploadAttempt.platform).filter(
                        PlatformUploadAttempt.account_id == str(account.id),
                        PlatformUploadAttempt.drive_file_id == drive_file_id,
                        PlatformUploadAttempt.success == True
                    ).distinct().all()
                    
                    successful_platform_names = [p[0] for p in already_successful_platforms]
                    
                    if successful_platform_names:
                        overlap = [p for p in platforms if p in successful_platform_names]
                        
                        if overlap:
                            allowed_platforms = [p for p in platforms if p not in successful_platform_names]
                            
                            if allowed_platforms:
                                self.logger.warning(
                                    f"⚠️ Platforms {', '.join(overlap)} already succeeded for {username}/{drive_file_id}. "
                                    f"Allowing retry of: {', '.join(allowed_platforms)}"
                                )
                                return {
                                    'valid': True,
                                    'message': f'Skipping already-successful platforms: {", ".join(overlap)}. Allowing: {", ".join(allowed_platforms)}',
                                    'allowed_platforms': allowed_platforms,
                                    'skipped_platforms': overlap
                                }
                            else:
                                return {
                                    'valid': False,
                                    'message': f"🚫 All requested platforms already succeeded for {username}: {', '.join(overlap)}. Preventing duplicate upload.",
                                    'allowed_platforms': [],
                                    'skipped_platforms': overlap
                                }
                    
            except SQLAlchemyError as e:
                self.logger.error(f"Error validating file assignment: {e}")
        
        return {'valid': True, 'message': f'File assignment valid for {username}', 'allowed_platforms': platforms}
    
    def upload_video(
        self,
        video_path: str,
        captions: Dict[str, str],
        username: str = 'aifunnymeme',
        platforms: List[str] = None,
        drive_file_id: str = None,
        scheduled_post_id: str = None,
        _accumulated_skipped: List[str] = None
    ) -> Dict:
        """Upload video to multiple platforms with safety checks, auto-retry, and platform fallback
        
        Args:
            video_path: Path to video file
            captions: Dict of platform-specific captions
            username: Account username
            platforms: List of platforms to upload to
            drive_file_id: Google Drive file ID
            scheduled_post_id: UUID of scheduled post (for tracking upload date)
            _accumulated_skipped: Internal parameter to track skipped platforms across retries
        """
        try:
            if not os.path.exists(video_path):
                self.logger.error(f"Video file not found: {video_path}")
                return {'success': False, 'error': 'Video file not found'}
            
            # CRITICAL: Validate Upload-Post profile exists before attempting upload
            profile_validation = self.validate_uploadpost_profile(username)
            if not profile_validation['valid']:
                error_msg = profile_validation['error']
                self.logger.error(f"❌ Upload-Post profile validation failed for {username}: {error_msg}")
                return {
                    'success': False,
                    'error': f"Profile Error: {error_msg}. Please check Upload-Post.com dashboard.",
                    'profile_error': True
                }
            
            self.logger.info(f"✅ Upload-Post profile validated: {profile_validation['profile_name']}")
            
            if platforms is None:
                platforms = self.enabled_platforms.copy()
            
            # CRITICAL: Only use platforms that this account actually has configured
            # Get account's configured platforms from database
            account = self.account_manager.get_account(username)
            if account:
                account_platforms = account.get('platforms', [])
                # Intersect requested platforms with account's platforms
                original_platforms = platforms.copy()
                platforms = [p for p in platforms if p in account_platforms]
                
                if set(original_platforms) != set(platforms):
                    removed = set(original_platforms) - set(platforms)
                    self.logger.warning(f"Removed unconfigured platforms for {username}: {removed}")
                    self.logger.info(f"Using account platforms: {platforms}")
            
            skip_reasons = {}
            
            # SMART DETECTION: Check Upload-Post API for actually connected platforms
            connected_platforms = self.get_connected_platforms(username)
            if connected_platforms:
                original_platforms = platforms.copy()
                platforms = [p for p in platforms if p in connected_platforms]
                
                if set(original_platforms) != set(platforms):
                    removed = set(original_platforms) - set(platforms)
                    self.logger.warning(f"⚠️ Upload-Post Detection: {username} has {removed} in bot config but NOT connected in Upload-Post!")
                    self.logger.info(f"✅ Auto-filtered to connected platforms only: {platforms}")
                    
                    # Store skip reasons for removed platforms
                    for platform in removed:
                        skip_reasons[platform] = f"Platform not connected in Upload-Post (auto-detected)"
            
            if _accumulated_skipped is None:
                _accumulated_skipped = []
            
            if drive_file_id:
                validation = self.validate_file_assignment(drive_file_id, username, platforms)
                if not validation['valid']:
                    self.logger.error(f"File assignment validation failed: {validation['message']}")
                    return {
                        'success': False,
                        'error': f"Assignment validation failed: {validation['message']}",
                        'duplicate_prevented': True
                    }
                
                if 'allowed_platforms' in validation and validation['allowed_platforms'] != platforms:
                    self.logger.info(f"File assignment validated with platform filtering: {validation['message']}")
                    platforms = validation['allowed_platforms']
                    if 'skipped_platforms' in validation:
                        for skipped in validation['skipped_platforms']:
                            skip_reasons[skipped] = "Already successfully uploaded"
                            if skipped not in _accumulated_skipped:
                                _accumulated_skipped.append(skipped)
                else:
                    self.logger.info(f"File assignment validated: {validation['message']}")
            
            allowed_platforms = []
            newly_skipped = []
            
            account_obj = None
            if drive_file_id:
                try:
                    with SessionLocal() as session:
                        account_obj = session.query(Account).filter(Account.username == username).first()
                except:
                    pass
            
            for platform in platforms:
                if platform not in _accumulated_skipped:
                    # Check can_post_to_platform for ALL platforms (including TikTok/YouTube)
                    can_post, skip_reason = self.account_manager.can_post_to_platform(username, platform)
                    
                    # For TikTok/YouTube: Bypass ONLY daily-limit check, respect other gates (including KPI)
                    if platform in ['tiktok', 'youtube']:
                        if not can_post and skip_reason:
                            # Check if failure is ONLY due to daily limit
                            if 'daily limit' in skip_reason.lower() or 'limit reached' in skip_reason.lower():
                                self.logger.info(f"✅ {platform}: Bypassing daily limit check - will let API decide")
                                # Still need to check KPI limit (account-level limit)
                                if self._can_post_to_platform(platform, username):
                                    allowed_platforms.append(platform)
                                else:
                                    # KPI limit reached - respect it
                                    self.logger.warning(f"⚠️ Skipping {platform}: KPI limit reached")
                                    newly_skipped.append(platform)
                                    skip_reasons[platform] = "KPI posting limit reached"
                            else:
                                # Other failures (disabled, disconnected, etc.) should still skip
                                self.logger.warning(f"⚠️ Skipping {platform}: {skip_reason}")
                                newly_skipped.append(platform)
                                skip_reasons[platform] = skip_reason
                        else:
                            # can_post is True, still check KPI limit (must respect account-level limits)
                            if self._can_post_to_platform(platform, username):
                                allowed_platforms.append(platform)
                            else:
                                # KPI limit reached - respect it
                                self.logger.warning(f"⚠️ Skipping {platform}: KPI limit reached")
                                newly_skipped.append(platform)
                                skip_reasons[platform] = "KPI posting limit reached"
                    else:
                        # Keep pre-upload checks for Instagram, X, Threads (more strict limits)
                        if can_post:
                            if self._can_post_to_platform(platform, username):
                                allowed_platforms.append(platform)
                            else:
                                # KPI limit reached - schedule retry
                                self.logger.info(f"Pre-upload check: Platform '{platform}' at KPI limit, skipping")
                                newly_skipped.append(platform)
                                
                                # Get next available slot for retry scheduling
                                if account_obj and drive_file_id:
                                    retry_time = self.account_manager.get_next_available_slot(username, platform)
                                    
                                    if retry_time:
                                        try:
                                            with SessionLocal() as session:
                                                existing_attempts = session.query(PlatformUploadAttempt).filter(
                                                    PlatformUploadAttempt.account_id == account_obj.id,
                                                    PlatformUploadAttempt.drive_file_id == drive_file_id,
                                                    PlatformUploadAttempt.platform == platform
                                                ).count()
                                                
                                                attempt_number = existing_attempts + 1
                                                
                                                platform_attempt = PlatformUploadAttempt(
                                                    account_id=account_obj.id,
                                                    scheduled_post_id=scheduled_post_id,
                                                    drive_file_id=drive_file_id,
                                                    filename=os.path.basename(video_path),
                                                    upload_date=datetime.now(),
                                                    platform=platform,
                                                    attempt_number=attempt_number,
                                                    timestamp=datetime.now(),
                                                    success=False,
                                                    error_reason=f"KPI limit - rescheduled for {retry_time.isoformat()}"
                                                )
                                                session.add(platform_attempt)
                                                session.commit()
                                                
                                                skip_reasons[platform] = f"KPI limit reached - scheduled retry for {retry_time.strftime('%I:%M %p')}"
                                                self.logger.info(f"📅 Scheduled retry for {platform}: {retry_time.strftime('%Y-%m-%d %I:%M %p')}")
                                        except Exception as e:
                                            self.logger.error(f"Failed to log retry schedule for {platform}: {e}")
                                            skip_reasons[platform] = "KPI posting limit reached"
                                    else:
                                        skip_reasons[platform] = "KPI posting limit reached"
                                else:
                                    skip_reasons[platform] = "KPI posting limit reached"
                        else:
                            self.logger.warning(f"⚠️ Skipping {platform}: {skip_reason}")
                            newly_skipped.append(platform)
                            
                            if skip_reason and "daily limit" in skip_reason.lower() and account_obj and drive_file_id:
                                retry_time = self.account_manager.get_next_available_slot(username, platform)
                                
                                if retry_time:
                                    try:
                                        with SessionLocal() as session:
                                            existing_attempts = session.query(PlatformUploadAttempt).filter(
                                                PlatformUploadAttempt.account_id == account_obj.id,
                                                PlatformUploadAttempt.drive_file_id == drive_file_id,
                                                PlatformUploadAttempt.platform == platform
                                            ).count()
                                            
                                            attempt_number = existing_attempts + 1
                                            
                                            platform_attempt = PlatformUploadAttempt(
                                                account_id=account_obj.id,
                                                scheduled_post_id=scheduled_post_id,
                                                drive_file_id=drive_file_id,
                                                filename=os.path.basename(video_path),
                                                upload_date=datetime.now(),
                                                platform=platform,
                                                attempt_number=attempt_number,
                                                timestamp=datetime.now(),
                                                success=False,
                                                error_reason=f"Daily limit - rescheduled for {retry_time.isoformat()}"
                                            )
                                            session.add(platform_attempt)
                                            session.commit()
                                            
                                            skip_reasons[platform] = f"Daily limit reached - scheduled retry for {retry_time.strftime('%I:%M %p')}"
                                            self.logger.info(f"📅 Scheduled retry for {platform}: {retry_time.strftime('%Y-%m-%d %I:%M %p')}")
                                    except Exception as e:
                                        self.logger.error(f"Failed to log retry schedule for {platform}: {e}")
                                        skip_reasons[platform] = skip_reason
                                else:
                                    skip_reasons[platform] = skip_reason
                            else:
                                skip_reasons[platform] = skip_reason
            
            skipped_platforms = _accumulated_skipped + newly_skipped
            
            if not allowed_platforms:
                self.logger.warning("All platforms have reached daily limits - skipping upload entirely")
                return {
                    'success': False,
                    'error': 'Daily limits reached for all platforms',
                    'skipped_platforms': skipped_platforms,
                    'skip_reasons': skip_reasons,
                    'auto_skipped': True
                }
            
            if skipped_platforms:
                self.logger.warning(f"Auto-excluded platforms at daily limit: {', '.join(skipped_platforms)}")
            
            transcoded_video_path = None
            actual_video_path = video_path
            
            if 'instagram' in allowed_platforms:
                self.logger.info("Instagram detected in platforms - validating video for Instagram requirements")
                
                validation_result = self.validate_video_for_instagram(video_path)
                
                if validation_result['valid']:
                    self.logger.info("Video passes Instagram validation - no transcoding needed")
                elif validation_result['fixable']:
                    self.logger.warning(f"Video failed Instagram validation but is fixable: {validation_result['error']}")
                    self.logger.info("Attempting to transcode video for Instagram compatibility...")
                    
                    transcode_result = self.transcode_for_instagram(video_path)
                    
                    if transcode_result['success']:
                        transcoded_video_path = transcode_result['path']
                        actual_video_path = transcoded_video_path
                        self.logger.info(f"Successfully transcoded video for Instagram: {transcoded_video_path}")
                    else:
                        self.logger.error(f"Transcoding failed: {transcode_result['error']}")
                        self.logger.warning("Removing Instagram from upload platforms due to transcoding failure")
                        allowed_platforms.remove('instagram')
                        skipped_platforms.append('instagram')
                        skip_reasons['instagram'] = f"Video validation failed: {validation_result['error']} (transcoding failed)"
                        
                        if not allowed_platforms:
                            if transcoded_video_path and os.path.exists(transcoded_video_path):
                                try:
                                    os.remove(transcoded_video_path)
                                    self.logger.info(f"Cleaned up failed transcoded file: {transcoded_video_path}")
                                except:
                                    pass
                            
                            return {
                                'success': False,
                                'error': f"Video incompatible with Instagram and transcoding failed: {transcode_result['error']}",
                                'skipped_platforms': skipped_platforms,
                                'skip_reasons': skip_reasons,
                                'validation_error': validation_result['error']
                            }
                else:
                    self.logger.error(f"Video incompatible with Instagram (not fixable): {validation_result['error']}")
                    self.logger.warning("Removing Instagram from upload platforms")
                    allowed_platforms.remove('instagram')
                    skipped_platforms.append('instagram')
                    skip_reasons['instagram'] = f"Video incompatible: {validation_result['error']}"
                    
                    if not allowed_platforms:
                        return {
                            'success': False,
                            'error': f"Video incompatible with Instagram: {validation_result['error']}",
                            'skipped_platforms': skipped_platforms,
                            'skip_reasons': skip_reasons,
                            'validation_error': validation_result['error']
                        }
            
            self._add_random_delay()
            
            url = f"{self.base_url}/api/upload"
            headers = {'Authorization': f'Apikey {self.api_key}'}
            
            files = {'video': open(actual_video_path, 'rb')}
            
            universal_caption = next(iter(captions.values())) if captions else "Check out this video!"
            
            # CRITICAL FIX: Use Upload-Post profile name if configured, otherwise fall back to username
            uploadpost_user = username
            if account and account.get('uploadpost_profile_name'):
                uploadpost_user = account['uploadpost_profile_name']
                self.logger.info(f"✅ Using Upload-Post profile: '{uploadpost_user}' (mapped from '{username}')")
            else:
                self.logger.warning(f"⚠️ No Upload-Post profile configured for '{username}', using username as fallback")
            
            data = [
                ('user', uploadpost_user),
                ('title', universal_caption[:280])
            ]
            
            # CRITICAL LOGGING: Show exactly what we're sending to Upload-Post
            self.logger.info(f"🔍 UPLOAD REQUEST for account '{username}':")
            self.logger.info(f"   Upload-Post Profile: '{uploadpost_user}'")
            self.logger.info(f"   Platforms: {allowed_platforms}")
            self.logger.info(f"   Video: {os.path.basename(video_path)}")
            
            for platform in allowed_platforms:
                data.append(('platform[]', platform))
            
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
                
                if response.status_code == 429:
                    failed_platform = None
                    try:
                        error_data = response.json()
                        failed_platform = error_data.get('platform', '')
                    except:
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
                        
                        allowed_platforms.remove(failed_platform)
                        skipped_platforms.append(failed_platform)
                        
                        if allowed_platforms:
                            self.logger.info(f"Retrying upload with platforms: {', '.join(allowed_platforms)}")
                            return self.upload_video(
                                video_path=video_path,
                                captions=captions,
                                username=username,
                                platforms=allowed_platforms,
                                drive_file_id=drive_file_id,
                                scheduled_post_id=scheduled_post_id,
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
                        self.logger.warning(f"429 error but couldn't determine failed platform: {response.text[:200]}")
            
            response.raise_for_status()
            result_data = response.json()
            
            self.logger.info(f"Upload API response: {result_data}")
            
            request_id = result_data.get('request_id')
            
            if request_id:
                self.logger.info(f"Upload sent to background, checking status with request_id: {request_id}")
                
                status_result = self.check_upload_status(request_id)
                
                if not status_result.get('success'):
                    self.logger.error(f"Background upload failed: {status_result.get('error')}")
                    return {
                        'success': False,
                        'error': status_result.get('error', 'Background upload failed'),
                        'platforms': allowed_platforms,
                        'skipped_platforms': skipped_platforms
                    }
                
                # CRITICAL FIX: Process results list into platform_urls dict (same as synchronous path)
                from urllib.parse import quote
                platform_urls = status_result.get('platform_urls', {})
                
                # If platform_urls not already processed, build it from results
                if not platform_urls and 'results' in status_result:
                    results = status_result['results']
                    if isinstance(results, list):
                        for platform_result in results:
                            if isinstance(platform_result, dict):
                                platform = platform_result.get('platform')
                                url = platform_result.get('post_url') or platform_result.get('url')
                                if platform and url:
                                    url_encoded = quote(url, safe=':/?#[]@!$&\'()*+,;=')
                                    platform_urls[platform] = {'url': url_encoded}
                                elif platform:
                                    platform_urls[platform] = platform_result
                
                result = {
                    'success': True,
                    'platforms': allowed_platforms,
                    'skipped_platforms': skipped_platforms,
                    'skip_reasons': skip_reasons,
                    'response': {'results': status_result.get('results', [])},
                    'platform_urls': platform_urls
                }
            else:
                from urllib.parse import quote
                platform_urls = {}
                if 'results' in result_data:
                    results = result_data['results']
                    
                    if isinstance(results, dict):
                        # Handle dict case: results is {platform: data}
                        for platform, platform_data in results.items():
                            if isinstance(platform_data, dict) and 'url' in platform_data:
                                url = platform_data['url']
                                url_encoded = quote(url, safe=':/?#[]@!$&\'()*+,;=')
                                platform_urls[platform] = {'url': url_encoded}
                            else:
                                platform_urls[platform] = platform_data
                    elif isinstance(results, list):
                        # Handle list case: results is [{"platform": name, ...}]
                        for platform_result in results:
                            if isinstance(platform_result, dict):
                                platform = platform_result.get('platform')
                                url = platform_result.get('post_url') or platform_result.get('url')
                                if platform and url:
                                    url_encoded = quote(url, safe=':/?#[]@!$&\'()*+,;=')
                                    platform_urls[platform] = {'url': url_encoded}
                                elif platform:
                                    platform_urls[platform] = platform_result
                
                # CRITICAL LOGGING: Show exactly what URLs Upload-Post returned
                self.logger.info(f"🔍 UPLOAD RESPONSE for account '{username}':")
                for platform, url_data in platform_urls.items():
                    url = url_data.get('url', 'no URL') if isinstance(url_data, dict) else str(url_data)
                    self.logger.info(f"   {platform}: {url}")
                
                result = {
                    'success': True,
                    'platforms': allowed_platforms,
                    'skipped_platforms': skipped_platforms,
                    'skip_reasons': skip_reasons,
                    'response': result_data,
                    'platform_urls': platform_urls
                }
            
            platform_tracking = self._record_post(
                allowed_platforms, 
                video_path, 
                result, 
                username, 
                drive_file_id,
                scheduled_post_id
            )
            
            result['platform_results'] = platform_tracking.get('platform_results', {})
            result['successful_platforms'] = platform_tracking.get('successful_platforms', [])
            result['failed_platforms'] = platform_tracking.get('failed_platforms', [])
            
            if transcoded_video_path and os.path.exists(transcoded_video_path):
                try:
                    os.remove(transcoded_video_path)
                    self.logger.info(f"Cleaned up temporary transcoded file: {transcoded_video_path}")
                except Exception as e:
                    self.logger.warning(f"Failed to clean up transcoded file: {e}")
            
            return result
            
        except requests.exceptions.RequestException as e:
            self.logger.error(f"Upload request failed: {e}")
            
            # Log platform attempts as failed so retry system can pick them up
            try:
                with SessionLocal() as session:
                    account = session.query(Account).filter(Account.username == username).first()
                    if account and 'platforms' in locals() and platforms:
                        # Create a failed result for all platforms being attempted
                        error_message = f"API timeout: {str(e)}"
                        failed_result = {
                            'success': False,
                            'response': {
                                'results': {}
                            }
                        }
                        
                        # Mark each platform as failed with the timeout error
                        for platform in platforms:
                            failed_result['response']['results'][platform] = {
                                'platform': platform,
                                'success': False,
                                'error': error_message,
                                'error_message': error_message
                            }
                        
                        # Log the failed attempts so retry system can pick them up
                        self._log_platform_attempt(
                            account_id=str(account.id),
                            platforms=platforms,
                            video_path=video_path,
                            result=failed_result,
                            drive_file_id=drive_file_id,
                            scheduled_post_id=scheduled_post_id
                        )
                        self.logger.info(f"Logged {len(platforms)} platform failures for retry: {platforms}")
            except Exception as log_error:
                self.logger.error(f"Failed to log platform attempts after API error: {log_error}")
            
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
            
            try:
                if 'transcoded_video_path' in locals() and transcoded_video_path and os.path.exists(transcoded_video_path):
                    os.remove(transcoded_video_path)
                    self.logger.info(f"Finally block: Cleaned up transcoded file: {transcoded_video_path}")
            except:
                pass
    
    def get_daily_stats(self, username: Optional[str] = None) -> Dict:
        """Get posting statistics for today (legacy - use AccountManager instead)"""
        stats = {}
        
        account = None
        if username:
            account = self.account_manager.get_account(username)
        
        for platform in self.enabled_platforms:
            posts_today = self._get_posts_today(platform)
            
            platform_limit = 10
            if account:
                platform_limit = self.account_manager.get_platform_limit(account, platform) or 10
            
            stats[platform] = {
                'posts_today': posts_today,
                'daily_limit': platform_limit,
                'remaining': platform_limit - posts_today,
                'can_post': posts_today < platform_limit
            }
        
        return stats
    
    def get_posting_history(self, days: int = 7) -> List[Dict]:
        """Get posting history for the last N days"""
        try:
            with SessionLocal() as session:
                cutoff_date = datetime.now() - timedelta(days=days)
                
                history_entries = session.query(PostingHistory).join(Account).filter(
                    PostingHistory.timestamp > cutoff_date
                ).order_by(PostingHistory.timestamp.desc()).all()
                
                recent_posts = []
                for entry in history_entries:
                    recent_posts.append({
                        'timestamp': entry.timestamp.isoformat(),
                        'platforms': entry.platforms or [],
                        'video': entry.video_filename,
                        'username': entry.account.username,
                        'drive_file_id': entry.drive_file_id,
                        'success': entry.success,
                        'response': entry.response or {}
                    })
                
                return recent_posts
        except SQLAlchemyError as e:
            self.logger.error(f"Error getting posting history: {e}")
            return []
