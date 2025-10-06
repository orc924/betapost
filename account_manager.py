"""
Account Manager
Manages multiple Upload-Post accounts with KPI limits and folder configurations
KPI system uses 24-hour rolling window from first post
"""

import json
import os
import logging
from typing import Dict, List, Optional
from datetime import datetime, timedelta
import pytz


class AccountManager:
    """Manages account configurations and KPI tracking (24-hour rolling window)"""
    
    def __init__(self, config_file: str = "logs/accounts.json", metrics_file: str = "logs/rolling_metrics.json"):
        self.config_file = config_file
        self.metrics_file = metrics_file
        self.logger = logging.getLogger('AccountManager')
        self.ny_tz = pytz.timezone('America/New_York')
        
        os.makedirs(os.path.dirname(config_file), exist_ok=True)
        
        self.accounts = self._load_accounts()
        self.post_timestamps = self._load_metrics()
        
        self._cleanup_old_metrics()
    
    def _load_accounts(self) -> Dict:
        """Load account configurations"""
        if os.path.exists(self.config_file):
            with open(self.config_file, 'r') as f:
                return json.load(f)
        return {}
    
    def _save_accounts(self):
        """Save account configurations"""
        with open(self.config_file, 'w') as f:
            json.dump(self.accounts, f, indent=2)
    
    def _load_metrics(self) -> Dict:
        """Load post timestamps (rolling 24-hour window) - per platform"""
        if os.path.exists(self.metrics_file):
            with open(self.metrics_file, 'r') as f:
                data = json.load(f)
                # Migrate old format (flat list) to new format (per-platform dict)
                migrated = {}
                for username, timestamps in data.items():
                    if isinstance(timestamps, list):
                        # Old format: convert to per-platform
                        self.logger.info(f"Migrating {username} from old flat format to per-platform format")
                        migrated[username] = {
                            'tiktok': timestamps.copy(),
                            'youtube': timestamps.copy(),
                            'instagram': timestamps.copy(),
                            'x': timestamps.copy(),
                            'threads': timestamps.copy()
                        }
                    elif isinstance(timestamps, dict):
                        # New format: already per-platform, but ensure X exists
                        migrated[username] = timestamps
                        # Add X if missing (for accounts created before X integration)
                        if 'x' not in migrated[username]:
                            migrated[username]['x'] = []
                        # Add Threads if missing (for accounts created before Threads integration)
                        if 'threads' not in migrated[username]:
                            migrated[username]['threads'] = []
                return migrated
        return {}
    
    def _save_metrics(self):
        """Save post timestamps"""
        with open(self.metrics_file, 'w') as f:
            json.dump(self.post_timestamps, f, indent=2)
    
    def _cleanup_old_metrics(self):
        """Remove post timestamps older than 24 hours (per platform)"""
        now = datetime.now(self.ny_tz)
        cutoff = now - timedelta(hours=24)
        
        for username in list(self.post_timestamps.keys()):
            if not isinstance(self.post_timestamps[username], dict):
                continue
            
            platforms_to_delete = []
            for platform, timestamps in self.post_timestamps[username].items():
                original_count = len(timestamps)
                self.post_timestamps[username][platform] = [
                    ts for ts in timestamps
                    if datetime.fromisoformat(ts) > cutoff
                ]
                cleaned = original_count - len(self.post_timestamps[username][platform])
                if cleaned > 0:
                    self.logger.info(f"Cleaned up {cleaned} old {platform} posts for {username}")
                
                if not self.post_timestamps[username][platform]:
                    platforms_to_delete.append(platform)
            
            for platform in platforms_to_delete:
                del self.post_timestamps[username][platform]
            
            if not self.post_timestamps[username]:
                del self.post_timestamps[username]
        
        self._save_metrics()
    
    def add_account(self, username: str, kpi_limit: Optional[int] = None, instant_folder_id: Optional[str] = None, 
                    scheduled_folder_id: Optional[str] = None, posted_folder_id: Optional[str] = None,
                    platforms: Optional[List[str]] = None):
        """Add or update an account (kpi_limit=None means unlimited)"""
        self.accounts[username] = {
            'username': username,
            'kpi_limit': kpi_limit,
            'instant_folder_id': instant_folder_id,
            'scheduled_folder_id': scheduled_folder_id,
            'posted_folder_id': posted_folder_id,
            'platforms': platforms or ['tiktok', 'youtube', 'instagram', 'x', 'threads'],
            'created_at': datetime.now(self.ny_tz).isoformat()
        }
        self._save_accounts()
        limit_str = kpi_limit if kpi_limit is not None else "unlimited"
        self.logger.info(f"Added/updated account: {username} with KPI limit {limit_str}")
    
    def get_account(self, username: str) -> Optional[Dict]:
        """Get account configuration"""
        return self.accounts.get(username)
    
    def list_accounts(self) -> List[str]:
        """List all registered accounts"""
        return list(self.accounts.keys())
    
    def set_kpi_limit(self, username: str, limit: int):
        """Set KPI limit for an account"""
        if username in self.accounts:
            self.accounts[username]['kpi_limit'] = limit
            self._save_accounts()
            self.logger.info(f"Updated KPI limit for {username}: {limit}")
            return True
        return False
    
    def get_kpi_limit(self, username: str) -> Optional[int]:
        """Get KPI limit for an account"""
        account = self.accounts.get(username)
        return account['kpi_limit'] if account else None
    
    def record_post(self, username: str, platforms: List[str] = None):
        """Record a post timestamp for specific platforms (for 24-hour rolling window)"""
        now = datetime.now(self.ny_tz)
        
        if username not in self.post_timestamps:
            self.post_timestamps[username] = {}
        
        # Default to all enabled platforms for this account
        if not platforms:
            account = self.get_account(username)
            platforms = account.get('platforms', ['tiktok', 'youtube', 'instagram', 'x', 'threads']) if account else ['tiktok', 'youtube', 'instagram', 'x', 'threads']
        
        for platform in platforms:
            if platform not in self.post_timestamps[username]:
                self.post_timestamps[username][platform] = []
            self.post_timestamps[username][platform].append(now.isoformat())
            count = self.get_posts_in_last_24h(username, platform)
            self.logger.info(f"Recorded {platform} post for {username}: {count} {platform} posts in last 24 hours")
        
        self._save_metrics()
    
    def get_posts_in_last_24h(self, username: str, platform: Optional[str] = None) -> int:
        """Get number of posts in last 24 hours for a platform (or all platforms if None)"""
        if username not in self.post_timestamps:
            return 0
        
        now = datetime.now(self.ny_tz)
        cutoff = now - timedelta(hours=24)
        
        if platform:
            # Count for specific platform
            timestamps = self.post_timestamps[username].get(platform, [])
            return sum(1 for ts in timestamps if datetime.fromisoformat(ts) > cutoff)
        else:
            # Count across all platforms (for backward compatibility)
            total = 0
            for platform_timestamps in self.post_timestamps[username].values():
                if isinstance(platform_timestamps, list):
                    total += sum(1 for ts in platform_timestamps if datetime.fromisoformat(ts) > cutoff)
            return total
    
    def can_post(self, username: str, platform: Optional[str] = None) -> bool:
        """Check if account can post to platform (under KPI limit or unlimited)
        If platform=None, checks if ANY platform can post"""
        account = self.get_account(username)
        if not account:
            return False
        
        kpi_limit = account['kpi_limit']
        if kpi_limit is None:
            return True
        
        if platform:
            # Check specific platform
            posts_last_24h = self.get_posts_in_last_24h(username, platform)
            return posts_last_24h < kpi_limit
        else:
            # Check if at least one platform can post
            platforms = account.get('platforms', ['tiktok', 'youtube', 'instagram', 'x', 'threads'])
            return any(self.can_post(username, p) for p in platforms)
    
    def get_remaining_posts(self, username: str, platform: Optional[str] = None) -> Optional[int]:
        """Get remaining posts allowed in 24-hour window for platform (None = unlimited)
        If platform=None, returns dict with per-platform remaining counts"""
        account = self.get_account(username)
        if not account:
            return 0
        
        kpi_limit = account['kpi_limit']
        if kpi_limit is None:
            return None
        
        if platform:
            # Get remaining for specific platform
            posts_last_24h = self.get_posts_in_last_24h(username, platform)
            return max(0, kpi_limit - posts_last_24h)
        else:
            # Get remaining for all platforms
            platforms = account.get('platforms', ['tiktok', 'youtube', 'instagram', 'x', 'threads'])
            return {
                p: max(0, kpi_limit - self.get_posts_in_last_24h(username, p))
                for p in platforms
            }
    
    def get_kpi_status(self, username: str) -> Optional[Dict]:
        """Get KPI status for an account with per-platform breakdown"""
        account = self.get_account(username)
        if not account:
            return None
        
        kpi_limit = account['kpi_limit']
        platforms = account.get('platforms', ['tiktok', 'youtube', 'instagram', 'x', 'threads'])
        
        # Build per-platform status
        platform_status = {}
        for platform in platforms:
            posts = self.get_posts_in_last_24h(username, platform)
            if kpi_limit is None:
                platform_status[platform] = {
                    'posts': posts,
                    'limit': 'Unlimited',
                    'remaining': 'Unlimited',
                    'can_post': True
                }
            else:
                remaining = max(0, kpi_limit - posts)
                platform_status[platform] = {
                    'posts': posts,
                    'limit': kpi_limit,
                    'remaining': remaining,
                    'can_post': posts < kpi_limit
                }
        
        # Total posts across all platforms
        total_posts = sum(p['posts'] for p in platform_status.values())
        
        return {
            'username': username,
            'kpi_limit': kpi_limit if kpi_limit is not None else 'Unlimited',
            'platforms': platform_status,
            'total_posts': total_posts,
            'can_post': any(p['can_post'] for p in platform_status.values())
        }
    
    def get_oldest_post_time(self, username: str, platform: Optional[str] = None) -> Optional[datetime]:
        """Get timestamp of oldest post in the 24-hour window (per platform or across all)"""
        if username not in self.post_timestamps or not self.post_timestamps[username]:
            return None
        
        now = datetime.now(self.ny_tz)
        cutoff = now - timedelta(hours=24)
        
        valid_timestamps = []
        
        if platform:
            # Get oldest for specific platform
            timestamps = self.post_timestamps[username].get(platform, [])
            valid_timestamps = [
                datetime.fromisoformat(ts)
                for ts in timestamps
                if datetime.fromisoformat(ts) > cutoff
            ]
        else:
            # Get oldest across all platforms
            for platform_timestamps in self.post_timestamps[username].values():
                if isinstance(platform_timestamps, list):
                    valid_timestamps.extend([
                        datetime.fromisoformat(ts)
                        for ts in platform_timestamps
                        if datetime.fromisoformat(ts) > cutoff
                    ])
        
        return min(valid_timestamps) if valid_timestamps else None
