"""
Account Manager
Manages multiple Upload-Post accounts with KPI limits and folder configurations
KPI system uses 24-hour rolling window from first post
"""

import os
import logging
from typing import Dict, List, Optional, Tuple
from datetime import datetime, timedelta
import pytz
from database import SessionLocal, Account, RollingMetric
from sqlalchemy.exc import SQLAlchemyError

PLATFORM_DAILY_LIMITS = {
    'tiktok': 6,      # Conservative limit to stay under TikTok's 8-10 spam threshold
    'youtube': 6,     # Conservative limit to stay under YouTube's quota
    'instagram': 15,  # More permissive
    'threads': 15,    # More permissive
    'x': 15          # More permissive
}


class AccountManager:
    """Manages account configurations and KPI tracking (24-hour rolling window)"""
    
    def __init__(self, config_file: str = "logs/accounts.json", metrics_file: str = "logs/rolling_metrics.json"):
        self.logger = logging.getLogger('AccountManager')
        self.ny_tz = pytz.timezone('Asia/Bangkok')
        
        self._cleanup_old_metrics()
    
    def _load_accounts(self) -> Dict:
        """Load account configurations from database"""
        try:
            with SessionLocal() as session:
                accounts = session.query(Account).all()
                
                result = {}
                for account in accounts:
                    result[account.username] = {
                        'username': account.username,
                        'kpi_limit': account.kpi_limit,
                        'instant_folder_id': account.instant_folder_id,
                        'scheduled_folder_id': account.scheduled_folder_id,
                        'posted_folder_id': account.posted_folder_id,
                        'platforms': account.platforms or ['tiktok', 'youtube', 'instagram', 'x', 'threads'],
                        'created_at': account.created_at.isoformat()
                    }
                
                return result
        except SQLAlchemyError as e:
            self.logger.error(f"Error loading accounts from database: {e}")
            return {}
    
    def _save_accounts(self):
        """No-op: Database saves are handled per operation with transactions"""
        pass
    
    def _load_metrics(self) -> Dict:
        """Load post timestamps (rolling 24-hour window) - per platform"""
        try:
            with SessionLocal() as session:
                now = datetime.now(self.ny_tz)
                cutoff = now - timedelta(hours=24)
                
                metrics = session.query(RollingMetric).join(Account).filter(
                    RollingMetric.posted_at > cutoff
                ).all()
                
                result = {}
                for metric in metrics:
                    username = metric.account.username
                    if username not in result:
                        result[username] = {}
                    
                    if metric.platform not in result[username]:
                        result[username][metric.platform] = []
                    
                    result[username][metric.platform].append(metric.posted_at.isoformat())
                
                return result
        except SQLAlchemyError as e:
            self.logger.error(f"Error loading metrics from database: {e}")
            return {}
    
    def _save_metrics(self):
        """No-op: Database saves are handled per operation with transactions"""
        pass
    
    def _cleanup_old_metrics(self):
        """Remove post timestamps older than 24 hours (per platform)"""
        try:
            with SessionLocal() as session:
                now = datetime.now(self.ny_tz)
                cutoff = now - timedelta(hours=24)
                
                old_metrics = session.query(RollingMetric).filter(
                    RollingMetric.posted_at <= cutoff
                ).all()
                
                count = len(old_metrics)
                for metric in old_metrics:
                    session.delete(metric)
                
                if count > 0:
                    session.commit()
                    self.logger.info(f"Cleaned up {count} old metrics")
                    
        except SQLAlchemyError as e:
            self.logger.error(f"Error cleaning up old metrics: {e}")
    
    def add_account(self, username: str, kpi_limit: Optional[int] = None, instant_folder_id: Optional[str] = None, 
                    scheduled_folder_id: Optional[str] = None, posted_folder_id: Optional[str] = None,
                    platforms: Optional[List[str]] = None):
        """Add or update an account (kpi_limit=None means unlimited)"""
        try:
            with SessionLocal() as session:
                account = session.query(Account).filter(Account.username == username).first()
                
                if account:
                    account.kpi_limit = kpi_limit if kpi_limit is not None else 10
                    account.instant_folder_id = instant_folder_id
                    account.scheduled_folder_id = scheduled_folder_id
                    account.posted_folder_id = posted_folder_id
                    account.platforms = platforms or ['tiktok', 'youtube', 'instagram', 'x', 'threads']
                else:
                    account = Account(
                        username=username,
                        kpi_limit=kpi_limit if kpi_limit is not None else 10,
                        instant_folder_id=instant_folder_id,
                        scheduled_folder_id=scheduled_folder_id,
                        posted_folder_id=posted_folder_id,
                        platforms=platforms or ['tiktok', 'youtube', 'instagram', 'x', 'threads']
                    )
                    session.add(account)
                
                session.commit()
                limit_str = kpi_limit if kpi_limit is not None else "unlimited"
                self.logger.info(f"Added/updated account: {username} with KPI limit {limit_str}")
                
        except SQLAlchemyError as e:
            self.logger.error(f"Error adding/updating account: {e}")
    
    def get_account(self, username: str) -> Optional[Dict]:
        """Get account configuration"""
        try:
            with SessionLocal() as session:
                account = session.query(Account).filter(Account.username == username).first()
                
                if account:
                    return {
                        'username': account.username,
                        'kpi_limit': account.kpi_limit,
                        'platform_limits': account.platform_limits or {},
                        'instant_folder_id': account.instant_folder_id,
                        'scheduled_folder_id': account.scheduled_folder_id,
                        'posted_folder_id': account.posted_folder_id,
                        'platforms': account.platforms or ['tiktok', 'youtube', 'instagram', 'x', 'threads'],
                        'created_at': account.created_at.isoformat()
                    }
                return None
        except SQLAlchemyError as e:
            self.logger.error(f"Error getting account: {e}")
            return None
    
    def list_accounts(self) -> List[str]:
        """List all registered accounts"""
        try:
            with SessionLocal() as session:
                accounts = session.query(Account.username).all()
                return [account.username for account in accounts]
        except SQLAlchemyError as e:
            self.logger.error(f"Error listing accounts: {e}")
            return []
    
    def set_kpi_limit(self, username: str, limit: int):
        """Set KPI limit for an account"""
        try:
            with SessionLocal() as session:
                account = session.query(Account).filter(Account.username == username).first()
                
                if account:
                    account.kpi_limit = limit
                    session.commit()
                    self.logger.info(f"Updated KPI limit for {username}: {limit}")
                    return True
                return False
        except SQLAlchemyError as e:
            self.logger.error(f"Error setting KPI limit: {e}")
            return False
    
    def get_kpi_limit(self, username: str) -> Optional[int]:
        """Get KPI limit for an account"""
        account = self.get_account(username)
        return account['kpi_limit'] if account else None
    
    def record_post(self, username: str, platforms: List[str] = None):
        """Record a post timestamp for specific platforms (for 24-hour rolling window)"""
        try:
            with SessionLocal() as session:
                account = session.query(Account).filter(Account.username == username).first()
                
                if not account:
                    self.logger.error(f"Account {username} not found")
                    return
                
                if not platforms:
                    platforms = account.platforms or ['tiktok', 'youtube', 'instagram', 'x', 'threads']
                
                now = datetime.now(self.ny_tz)
                
                for platform in platforms:
                    metric = RollingMetric(
                        account_id=account.id,
                        platform=platform,
                        posted_at=now
                    )
                    session.add(metric)
                    
                    count = self.get_posts_in_last_24h(username, platform)
                    self.logger.info(f"Recorded {platform} post for {username}: {count} {platform} posts in last 24 hours")
                
                session.commit()
                
        except SQLAlchemyError as e:
            self.logger.error(f"Error recording post: {e}")
    
    def get_posts_in_last_24h(self, username: str, platform: Optional[str] = None) -> int:
        """Get number of posts in last 24 hours for a platform (or all platforms if None)"""
        try:
            with SessionLocal() as session:
                now = datetime.now(self.ny_tz)
                cutoff = now - timedelta(hours=24)
                
                account = session.query(Account).filter(Account.username == username).first()
                
                if not account:
                    return 0
                
                if platform:
                    count = session.query(RollingMetric).filter(
                        RollingMetric.account_id == account.id,
                        RollingMetric.platform == platform,
                        RollingMetric.posted_at > cutoff
                    ).count()
                    return count
                else:
                    count = session.query(RollingMetric).filter(
                        RollingMetric.account_id == account.id,
                        RollingMetric.posted_at > cutoff
                    ).count()
                    return count
                    
        except SQLAlchemyError as e:
            self.logger.error(f"Error getting posts in last 24h: {e}")
            return 0
    
    def can_post_to_platform(self, username: str, platform: str) -> Tuple[bool, Optional[str]]:
        """Check if account can post to specific platform based on rolling 24h limit
        
        Returns:
            (can_post, skip_reason): (True, None) if can post, (False, reason) if limit reached
        """
        platform_limit = PLATFORM_DAILY_LIMITS.get(platform)
        if not platform_limit:
            return (True, None)
        
        posts_24h = self.get_posts_in_last_24h(username, platform)
        
        if posts_24h >= platform_limit:
            reason = f"{platform.title()} daily limit reached ({posts_24h}/{platform_limit} in 24h)"
            return (False, reason)
        
        return (True, None)
    
    def get_next_available_slot(self, username: str, platform: str) -> Optional[datetime]:
        """
        Calculate when a platform will have an available slot in rolling 24h window.
        
        Logic:
        - Query rolling_metrics for this account/platform
        - Find oldest post in 24h window
        - Return oldest_post_time + 24h + 5min buffer
        
        Args:
            username: The account username
            platform: The platform name (tiktok, youtube, etc.)
        
        Returns:
            datetime: When the platform will have space (timezone-aware), or None if can post now
        """
        try:
            with SessionLocal() as session:
                account = session.query(Account).filter(Account.username == username).first()
                
                if not account:
                    self.logger.error(f"Account {username} not found")
                    return None
                
                platform_limit = PLATFORM_DAILY_LIMITS.get(platform)
                if not platform_limit:
                    return None
                
                now = datetime.now(self.ny_tz)
                cutoff = now - timedelta(hours=24)
                
                oldest_post = session.query(RollingMetric).filter(
                    RollingMetric.account_id == account.id,
                    RollingMetric.platform == platform,
                    RollingMetric.posted_at > cutoff
                ).order_by(RollingMetric.posted_at.asc()).first()
                
                if not oldest_post:
                    return None
                
                retry_time = oldest_post.posted_at + timedelta(hours=24, minutes=5)
                
                self.logger.info(
                    f"Next available slot for {username}/{platform}: {retry_time.strftime('%Y-%m-%d %I:%M %p')} "
                    f"(oldest post: {oldest_post.posted_at.strftime('%Y-%m-%d %I:%M %p')})"
                )
                
                return retry_time
                
        except SQLAlchemyError as e:
            self.logger.error(f"Error calculating next available slot: {e}")
            return None
    
    def get_platform_limit(self, account: Dict, platform: str) -> Optional[int]:
        """Get the daily limit for a specific platform (uses platform_limits or falls back to kpi_limit)"""
        platform_limits = account.get('platform_limits', {})
        if platform_limits and platform in platform_limits:
            return platform_limits[platform]
        return account.get('kpi_limit')
    
    def can_post(self, username: str, platform: Optional[str] = None) -> bool:
        """Check if account can post to platform (under KPI limit or unlimited)
        If platform=None, checks if ANY platform can post"""
        account = self.get_account(username)
        if not account:
            return False
        
        if platform:
            platform_limit = self.get_platform_limit(account, platform)
            if platform_limit is None:
                return True
            posts_last_24h = self.get_posts_in_last_24h(username, platform)
            return posts_last_24h < platform_limit
        else:
            platforms = account.get('platforms', ['tiktok', 'youtube', 'instagram', 'x', 'threads'])
            return any(self.can_post(username, p) for p in platforms)
    
    def get_remaining_posts(self, username: str, platform: Optional[str] = None) -> Optional[int]:
        """Get remaining posts allowed in 24-hour window for platform (None = unlimited)
        If platform=None, returns dict with per-platform remaining counts"""
        account = self.get_account(username)
        if not account:
            return 0
        
        if platform:
            platform_limit = self.get_platform_limit(account, platform)
            if platform_limit is None:
                return None
            posts_last_24h = self.get_posts_in_last_24h(username, platform)
            return max(0, platform_limit - posts_last_24h)
        else:
            platforms = account.get('platforms', ['tiktok', 'youtube', 'instagram', 'x', 'threads'])
            result = {}
            for p in platforms:
                platform_limit = self.get_platform_limit(account, p)
                if platform_limit is None:
                    result[p] = None
                else:
                    posts_last_24h = self.get_posts_in_last_24h(username, p)
                    result[p] = max(0, platform_limit - posts_last_24h)
            return result
    
    def get_kpi_status(self, username: str) -> Optional[Dict]:
        """Get KPI status for an account with per-platform breakdown"""
        account = self.get_account(username)
        if not account:
            return None
        
        kpi_limit = account['kpi_limit']
        platforms = account.get('platforms', ['tiktok', 'youtube', 'instagram', 'x', 'threads'])
        
        platform_status = {}
        for platform in platforms:
            posts = self.get_posts_in_last_24h(username, platform)
            platform_limit = self.get_platform_limit(account, platform)
            
            if platform_limit is None:
                platform_status[platform] = {
                    'posts': posts,
                    'limit': 'Unlimited',
                    'remaining': 'Unlimited',
                    'can_post': True
                }
            else:
                remaining = max(0, platform_limit - posts)
                platform_status[platform] = {
                    'posts': posts,
                    'limit': platform_limit,
                    'remaining': remaining,
                    'can_post': posts < platform_limit
                }
        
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
        try:
            with SessionLocal() as session:
                now = datetime.now(self.ny_tz)
                cutoff = now - timedelta(hours=24)
                
                account = session.query(Account).filter(Account.username == username).first()
                
                if not account:
                    return None
                
                if platform:
                    metric = session.query(RollingMetric).filter(
                        RollingMetric.account_id == account.id,
                        RollingMetric.platform == platform,
                        RollingMetric.posted_at > cutoff
                    ).order_by(RollingMetric.posted_at.asc()).first()
                    
                    return metric.posted_at if metric else None
                else:
                    metric = session.query(RollingMetric).filter(
                        RollingMetric.account_id == account.id,
                        RollingMetric.posted_at > cutoff
                    ).order_by(RollingMetric.posted_at.asc()).first()
                    
                    return metric.posted_at if metric else None
                    
        except SQLAlchemyError as e:
            self.logger.error(f"Error getting oldest post time: {e}")
            return None
