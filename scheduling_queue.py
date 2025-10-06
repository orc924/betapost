"""
Scheduling Queue
Manages scheduled video posts with randomized time slots
"""

import json
import os
import logging
from typing import Dict, List, Optional
from datetime import datetime, timedelta
import pytz
import random
import uuid
from account_manager import AccountManager


class SchedulingQueue:
    """Manages queue of scheduled video posts"""
    
    def __init__(self, queue_file: str = "logs/scheduled_posts.json"):
        self.queue_file = queue_file
        self.logger = logging.getLogger('SchedulingQueue')
        self.ny_tz = pytz.timezone('America/New_York')
        
        os.makedirs(os.path.dirname(queue_file), exist_ok=True)
        
        self.queue = self._load_queue()
    
    def _load_queue(self) -> List[Dict]:
        """Load scheduled posts queue"""
        if os.path.exists(self.queue_file):
            with open(self.queue_file, 'r') as f:
                return json.load(f)
        return []
    
    def _save_queue(self):
        """Save scheduled posts queue"""
        with open(self.queue_file, 'w') as f:
            json.dump(self.queue, f, indent=2)
    
    def _generate_schedule_times_from_start(self, num_posts: int, start_time: datetime) -> List[datetime]:
        """Generate randomized schedule times starting from a specific time
        
        Args:
            num_posts: Number of posts to schedule
            start_time: Starting datetime (must be timezone-aware)
        
        Returns:
            List of datetime objects in NY timezone
        """
        if num_posts == 0:
            return []
        
        schedule_times = []
        
        # End of day is midnight (00:00) of the next calendar day
        end_of_day = start_time.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        
        time_until_end = (end_of_day - start_time).total_seconds() / 3600
        
        if num_posts == 1:
            schedule_times.append(start_time)
        else:
            hours_between = time_until_end / num_posts
            
            for i in range(num_posts):
                if i == 0:
                    scheduled_time = start_time
                else:
                    base_time = start_time + timedelta(hours=hours_between * i)
                    
                    max_jitter_minutes = int(hours_between * 60 * 0.5)
                    random_minutes = random.randint(0, max_jitter_minutes)
                    random_seconds = random.randint(0, 59)
                    
                    scheduled_time = base_time + timedelta(minutes=random_minutes, seconds=random_seconds)
                
                if scheduled_time < end_of_day:
                    schedule_times.append(scheduled_time)
        
        return schedule_times
    
    def _get_first_slot_time(self) -> datetime:
        """Get the first scheduling slot based on current NY time
        
        Returns:
            Datetime for first slot (30-60 min from now if past 9am, otherwise 9am today)
        """
        now_ny = datetime.now(self.ny_tz)
        
        if 9 <= now_ny.hour < 24:
            minutes_delay = random.randint(30, 60)
            first_slot = now_ny + timedelta(minutes=minutes_delay)
            
            # Cutoff is midnight of next day
            cutoff_midnight = now_ny.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
            
            if first_slot >= cutoff_midnight:
                first_slot = now_ny.replace(hour=9, minute=0, second=0, microsecond=0) + timedelta(days=1)
            
            return first_slot
        else:
            return now_ny.replace(hour=9, minute=0, second=0, microsecond=0)
    
    def is_file_already_scheduled_or_posted(self, drive_file_id: str, username: str = None, platforms: List[str] = None) -> Dict:
        """Check if a file ID is already in the queue OR posting history for the same platforms
        
        This is the MASTER duplicate prevention check. It checks:
        1. Current queue (pending, posted, processing)
        2. Posting history (previously uploaded videos)
        
        Args:
            drive_file_id: Google Drive file ID to check
            username: Optional account username to check for specific account ownership
            platforms: Optional list of platforms to check (if None, checks any platforms)
            
        Returns:
            Dict with:
            - 'exists': bool - True if file exists in queue/history for same platforms
            - 'username': str - Account that has the file (if exists)
            - 'status': str - Current status (if exists)
            - 'is_conflict': bool - True if file assigned to different account than requested
        """
        # STEP 1: Check current queue
        for post in self.queue:
            if post['drive_file_id'] == drive_file_id and post['status'] in ['pending', 'posted', 'processing']:
                # Check if it's the same account
                is_conflict = username and post['username'] != username
                
                # If platforms specified, check if there's overlap
                if platforms:
                    post_platforms = post.get('platforms', [])
                    # Check if there's any platform overlap
                    platform_overlap = any(p in post_platforms for p in platforms)
                    if not platform_overlap:
                        # No platform overlap, so not a duplicate
                        continue
                
                return {
                    'exists': True,
                    'username': post['username'],
                    'status': post['status'],
                    'is_conflict': is_conflict,
                    'message': f"File {drive_file_id} already {post['status']} for {post['username']} on platforms: {', '.join(post.get('platforms', []))}"
                }
        
        # STEP 2: Check posting history (CRITICAL for preventing re-uploads)
        history_file = "logs/posting_history.json"
        if os.path.exists(history_file):
            try:
                with open(history_file, 'r') as f:
                    history = json.load(f)
                
                history_posts = history.get('posts', [])
                for hist_entry in history_posts:
                    hist_drive_id = hist_entry.get('drive_file_id')
                    hist_username = hist_entry.get('username')
                    
                    if hist_drive_id == drive_file_id:
                        # Found in history - check account and platform match
                        is_conflict = username and hist_username and hist_username != username
                        
                        # If platforms specified, check overlap
                        if platforms:
                            hist_platforms = hist_entry.get('platforms', [])
                            platform_overlap = any(p in hist_platforms for p in platforms)
                            if not platform_overlap:
                                # No platform overlap, continue checking
                                continue
                        
                        return {
                            'exists': True,
                            'username': hist_username or 'Unknown',
                            'status': 'posted',
                            'is_conflict': is_conflict,
                            'message': f"File {drive_file_id} already posted for {hist_username} on platforms: {', '.join(hist_entry.get('platforms', []))}"
                        }
            except Exception as e:
                self.logger.error(f"Error checking posting history: {e}")
        
        return {'exists': False, 'is_conflict': False}
    
    def is_file_assigned_to_account(self, drive_file_id: str, username: str) -> bool:
        """Check if a file is already assigned to a specific account
        
        This prevents the same video from being posted to multiple accounts
        
        Args:
            drive_file_id: Google Drive file ID
            username: Account username
            
        Returns:
            True if file is assigned to this account, False otherwise
        """
        for post in self.queue:
            if post['drive_file_id'] == drive_file_id:
                if post['username'] == username:
                    return True
                else:
                    # File exists but for different account - this is a conflict!
                    self.logger.warning(f"File {drive_file_id} already assigned to {post['username']}, cannot assign to {username}")
                    return False
        return False
    
    def get_file_assignment(self, drive_file_id: str) -> Optional[Dict]:
        """Get the account assignment for a file
        
        Args:
            drive_file_id: Google Drive file ID
            
        Returns:
            Dict with username and status if file is assigned, None otherwise
        """
        for post in self.queue:
            if post['drive_file_id'] == drive_file_id:
                return {
                    'username': post['username'],
                    'status': post['status'],
                    'filename': post.get('filename', 'unknown')
                }
        return None
    
    def schedule_posts(self, username: str, drive_file_ids: List[str], filenames: List[str], remaining_kpi: Optional[int] = None, platforms: Optional[List[str]] = None) -> List[Dict]:
        """Schedule multiple posts with randomized times
        
        Args:
            username: Account username
            drive_file_ids: List of Google Drive file IDs
            filenames: List of filenames
            remaining_kpi: Optional remaining KPI slots for today (if None, schedules all for today)
            platforms: Optional list of platforms to post to (if None, uses account's default platforms)
        
        Returns:
            List of scheduled post objects
        """
        num_posts = len(drive_file_ids)
        
        # Get account info and determine platforms
        account_manager = AccountManager()
        account = account_manager.get_account(username)
        
        if platforms is None:
            # Use account's default platforms
            selected_platforms = account.get('platforms', ['tiktok', 'youtube', 'instagram', 'x', 'threads']) if account else ['tiktok', 'youtube', 'instagram', 'x', 'threads']
        else:
            # Use provided platforms
            selected_platforms = platforms
        
        # Check if user has existing scheduled posts
        existing_posts = [post for post in self.queue if post['username'] == username and post['status'] == 'pending']
        
        if existing_posts:
            # Find the latest scheduled time
            latest_time = max(datetime.fromisoformat(post['scheduled_at']) for post in existing_posts)
            # Start new posts 30-60 minutes after the last scheduled post
            buffer_minutes = random.randint(30, 60)
            first_slot = latest_time + timedelta(minutes=buffer_minutes)
            self.logger.info(f"Continuing schedule from last post at {latest_time.strftime('%I:%M %p')} + {buffer_minutes} min")
        else:
            # No existing posts, use default first slot logic
            first_slot = self._get_first_slot_time()
        
        # Get KPI limit for multi-day scheduling
        account_manager = AccountManager()
        account = account_manager.get_account(username)
        kpi_limit = account.get('kpi_limit') if account else None
        
        # Calculate how many posts can fit in first_slot's calendar day
        # Use first_slot's date to determine which day we're filling
        first_slot_date = first_slot.date()
        now_date = datetime.now(self.ny_tz).date()
        
        if first_slot_date == now_date and remaining_kpi is not None:
            # If scheduling for today and caller provided remaining_kpi, use it
            posts_for_today = min(num_posts, remaining_kpi)
        elif kpi_limit:
            # Otherwise, calculate capacity for first_slot's calendar day
            # Count posts already scheduled for that day
            day_start = first_slot.replace(hour=0, minute=0, second=0, microsecond=0)
            day_end = day_start + timedelta(days=1)
            
            already_scheduled_this_day = sum(
                1 for post in self.queue
                if post['username'] == username and post['status'] == 'pending' and
                day_start <= datetime.fromisoformat(post['scheduled_at']) < day_end
            )
            
            available_slots = max(kpi_limit - already_scheduled_this_day, 0)
            posts_for_today = min(num_posts, available_slots)
            self.logger.info(f"Day {first_slot_date} has {already_scheduled_this_day} posts, {available_slots} slots available")
        else:
            posts_for_today = num_posts
        
        # Generate schedule for first_slot's calendar day
        if posts_for_today > 0:
            today_times = self._generate_schedule_times_from_start(posts_for_today, first_slot)
            all_times = today_times
        else:
            today_times = []
            all_times = []
        
        # If there are remaining posts, schedule them across subsequent days
        remaining_posts = num_posts - posts_for_today
        if remaining_posts > 0 and kpi_limit is not None and kpi_limit > 0:
            # Start from next calendar day after first_slot
            next_day_9am = first_slot.replace(hour=9, minute=0, second=0, microsecond=0) + timedelta(days=1)
            
            # Schedule remaining posts across subsequent days
            current_day = next_day_9am
            posts_scheduled = 0
            
            while posts_scheduled < remaining_posts:
                posts_for_this_day = min(kpi_limit, remaining_posts - posts_scheduled)
                day_times = self._generate_schedule_times_from_start(posts_for_this_day, current_day)
                all_times.extend(day_times)
                posts_scheduled += posts_for_this_day
                
                self.logger.info(f"Scheduled {posts_for_this_day} posts for {current_day.strftime('%b %d')}")
                current_day += timedelta(days=1)
        elif remaining_posts > 0:
            # No KPI limit, schedule all remaining for tomorrow
            tomorrow_9am = first_slot.replace(hour=9, minute=0, second=0, microsecond=0) + timedelta(days=1)
            tomorrow_times = self._generate_schedule_times_from_start(remaining_posts, tomorrow_9am)
            all_times.extend(tomorrow_times)
        
        # CRITICAL: Filter out file IDs that are already scheduled or posted
        # AND detect cross-account conflicts
        filtered_files = []
        filtered_filenames = []
        skipped_count = 0
        
        for file_id, filename in zip(drive_file_ids, filenames):
            assignment_check = self.is_file_already_scheduled_or_posted(file_id, username, selected_platforms)
            
            # DEBUG: Log detailed check results
            self.logger.info(f"Duplicate check for {filename}: exists={assignment_check['exists']}, username={assignment_check.get('username', 'N/A')}, status={assignment_check.get('status', 'N/A')}, is_conflict={assignment_check.get('is_conflict', False)}")
            
            if assignment_check['exists']:
                if assignment_check['is_conflict']:
                    # File assigned to different account - this is a critical error!
                    self.logger.error(
                        f"CONFLICT: File {filename} already assigned to {assignment_check['username']}, "
                        f"cannot schedule for {username}"
                    )
                    skipped_count += 1
                else:
                    # File already scheduled/posted for same account - normal duplicate skip
                    self.logger.warning(f"Skipping duplicate file already in queue for {username}: {filename}")
                    skipped_count += 1
            else:
                filtered_files.append(file_id)
                filtered_filenames.append(filename)
        
        if skipped_count > 0:
            self.logger.info(f"Skipped {skipped_count} duplicate file(s) for {username}")
        
        # If all files are duplicates, return empty list
        if not filtered_files:
            self.logger.warning(f"All {len(drive_file_ids)} file(s) are already scheduled/posted for {username}")
            return []
        
        # Update counts to use filtered lists
        drive_file_ids = filtered_files
        filenames = filtered_filenames
        num_posts = len(drive_file_ids)
        
        # Recalculate schedule if needed after filtering
        if num_posts != len(all_times):
            if posts_for_today > 0:
                posts_for_today = min(num_posts, posts_for_today)
                today_times = self._generate_schedule_times_from_start(posts_for_today, first_slot)
                all_times = today_times
            else:
                today_times = []
                all_times = []
            
            remaining_posts = num_posts - posts_for_today
            if remaining_posts > 0 and kpi_limit is not None and kpi_limit > 0:
                next_day_9am = first_slot.replace(hour=9, minute=0, second=0, microsecond=0) + timedelta(days=1)
                current_day = next_day_9am
                posts_scheduled = 0
                
                while posts_scheduled < remaining_posts:
                    posts_for_this_day = min(kpi_limit, remaining_posts - posts_scheduled)
                    day_times = self._generate_schedule_times_from_start(posts_for_this_day, current_day)
                    all_times.extend(day_times)
                    posts_scheduled += posts_for_this_day
                    current_day += timedelta(days=1)
            elif remaining_posts > 0:
                tomorrow_9am = first_slot.replace(hour=9, minute=0, second=0, microsecond=0) + timedelta(days=1)
                tomorrow_times = self._generate_schedule_times_from_start(remaining_posts, tomorrow_9am)
                all_times.extend(tomorrow_times)
        
        scheduled_posts = []
        
        for i, (file_id, filename) in enumerate(zip(drive_file_ids, filenames)):
            if i >= len(all_times):
                self.logger.warning(f"Not enough time slots generated for all posts")
                break
            
            scheduled_time = all_times[i]
            scheduled_time_str = scheduled_time.isoformat()
            
            # CRITICAL: Check for time slot collision - prevent multiple posts at exact same time
            # Each post goes to all platforms, so 2 posts at same time = double posting to all platforms
            time_collision = False
            for existing_post in self.queue:
                if (existing_post['username'] == username and 
                    existing_post['status'] == 'pending' and 
                    existing_post['scheduled_at'] == scheduled_time_str):
                    self.logger.warning(
                        f"⚠️ Time slot collision detected: {username} already has post at {scheduled_time.strftime('%I:%M %p %Z')}"
                    )
                    time_collision = True
                    break
            
            if time_collision:
                # Skip this post and try next time slot
                self.logger.info(f"Skipping {filename} due to time collision, will use next available slot")
                continue
            
            # Determine which day this post belongs to (using midnight as boundary)
            today_cutoff = first_slot.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
            if scheduled_time < today_cutoff:
                scheduled_for_day = 'today'
            else:
                # Calculate which day based on the scheduled time
                days_from_now = (scheduled_time.date() - datetime.now(self.ny_tz).date()).days
                scheduled_for_day = f'day_{days_from_now}' if days_from_now > 1 else 'tomorrow'
            
            post = {
                'id': str(uuid.uuid4()),
                'username': username,
                'drive_file_id': file_id,
                'filename': filename,
                'scheduled_at': scheduled_time_str,
                'status': 'pending',
                'created_at': datetime.now(self.ny_tz).isoformat(),
                'posted_at': None,
                'scheduled_for_day': scheduled_for_day,
                'platforms': selected_platforms
            }
            
            self.queue.append(post)
            scheduled_posts.append(post)
            
            day_label = "today" if i < posts_for_today else scheduled_time.strftime('%b %d')
            self.logger.info(f"Scheduled post for {username} ({day_label}): {filename} at {scheduled_time.strftime('%I:%M %p %Z')}")
        
        self._save_queue()
        return scheduled_posts
    
    def get_pending_posts(self) -> List[Dict]:
        """Get all pending scheduled posts"""
        return [post for post in self.queue if post['status'] == 'pending']
    
    def get_pending_by_username(self, username: str) -> List[Dict]:
        """Get pending scheduled posts for a specific username"""
        return [post for post in self.queue if post['status'] == 'pending' and post['username'] == username]
    
    def get_due_posts(self) -> List[Dict]:
        """Get posts that are due to be posted now"""
        now_naive = datetime.now()
        now_ny = self.ny_tz.localize(now_naive)
        due_posts = []
        
        for post in self.queue:
            if post['status'] == 'pending':
                scheduled_time = datetime.fromisoformat(post['scheduled_at'])
                if scheduled_time <= now_ny:
                    due_posts.append(post)
        
        return due_posts
    
    def mark_as_processing(self, post_id: str):
        """Mark a scheduled post as currently being processed
        
        This prevents race conditions where multiple scheduler iterations
        pick up the same post if processing takes longer than the loop interval.
        """
        for post in self.queue:
            if post['id'] == post_id:
                post['status'] = 'processing'
                post['processing_started_at'] = datetime.now(self.ny_tz).isoformat()
                self._save_queue()
                self.logger.info(f"Marked post {post_id} as processing")
                return True
        return False
    
    def get_user_scheduled_posts(self, username: str) -> List[Dict]:
        """Get scheduled posts for a specific user"""
        return [post for post in self.queue if post['username'] == username and post['status'] == 'pending']
    
    def count_scheduled_posts_today(self, username: str) -> int:
        """Count how many posts are already scheduled for today for this user
        
        This is CRITICAL for KPI enforcement - we need to count pending scheduled posts
        to avoid bunching when the daily limit is reached
        """
        now_ny = datetime.now(self.ny_tz)
        # Today starts at midnight (00:00)
        today_start = now_ny.replace(hour=0, minute=0, second=0, microsecond=0)
        
        tomorrow_start = today_start + timedelta(days=1)
        
        count = 0
        for post in self.queue:
            if post['username'] == username and post['status'] == 'pending':
                scheduled_time = datetime.fromisoformat(post['scheduled_at'])
                if today_start <= scheduled_time < tomorrow_start:
                    count += 1
        
        return count
    
    def mark_as_posted(self, post_id: str):
        """Mark a scheduled post as completed"""
        for post in self.queue:
            if post['id'] == post_id:
                post['status'] = 'posted'
                post['posted_at'] = datetime.now(self.ny_tz).isoformat()
                self._save_queue()
                self.logger.info(f"Marked post {post_id} as posted")
                return True
        return False
    
    def mark_as_failed(self, post_id: str, error: str):
        """Mark a scheduled post as failed"""
        for post in self.queue:
            if post['id'] == post_id:
                post['status'] = 'failed'
                post['error'] = error
                post['failed_at'] = datetime.now(self.ny_tz).isoformat()
                self._save_queue()
                self.logger.error(f"Marked post {post_id} as failed: {error}")
                return True
        return False
    
    def cancel_post(self, post_id: str) -> bool:
        """Cancel a scheduled post"""
        for post in self.queue:
            if post['id'] == post_id and post['status'] == 'pending':
                post['status'] = 'cancelled'
                post['cancelled_at'] = datetime.now(self.ny_tz).isoformat()
                self._save_queue()
                self.logger.info(f"Cancelled post {post_id}")
                return True
        return False
    
    def delete_post(self, post_id: str) -> bool:
        """Delete a specific post by ID
        
        Args:
            post_id: The unique post ID to delete
            
        Returns:
            True if post was found and deleted, False otherwise
        """
        initial_count = len(self.queue)
        self.queue = [post for post in self.queue if post['id'] != post_id]
        
        if len(self.queue) < initial_count:
            self._save_queue()
            self.logger.info(f"Deleted post {post_id}")
            return True
        
        return False
    
    def clear_all_posts_for_account(self, username: str) -> int:
        """Remove ALL posts for an account, regardless of status
        
        This is the nuclear option - it removes pending, processing, posted, and failed posts.
        Use when you need to completely clear an account's queue.
        
        Returns:
            Number of posts removed
        """
        initial_count = len(self.queue)
        self.queue = [post for post in self.queue if post['username'] != username]
        removed_count = initial_count - len(self.queue)
        
        if removed_count > 0:
            self._save_queue()
            self.logger.warning(f"Cleared {removed_count} posts for account {username}")
        
        return removed_count
    
    def reset_stuck_processing_posts(self, timeout_minutes: int = 5) -> int:
        """Reset posts stuck in 'processing' state back to 'failed'
        
        If a post has been in 'processing' for longer than timeout_minutes,
        it's likely the bot crashed mid-upload. Mark it as failed.
        
        Args:
            timeout_minutes: Minutes after which to consider a processing post as stuck
        
        Returns:
            Number of posts reset
        """
        now_ny = datetime.now(self.ny_tz)
        reset_count = 0
        
        for post in self.queue:
            if post['status'] == 'processing':
                processing_started = post.get('processing_started_at')
                if processing_started:
                    started_time = datetime.fromisoformat(processing_started)
                    elapsed = (now_ny - started_time).total_seconds() / 60
                    
                    if elapsed > timeout_minutes:
                        post['status'] = 'failed'
                        post['error'] = f'Upload timeout - stuck in processing for {elapsed:.1f} minutes'
                        post['failed_at'] = now_ny.isoformat()
                        reset_count += 1
                        self.logger.warning(f"Reset stuck post {post['id']} ({post['filename']}) after {elapsed:.1f} minutes")
        
        if reset_count > 0:
            self._save_queue()
        
        return reset_count
    
    def cleanup_old_posts(self, days: int = 7):
        """Remove posts older than specified days"""
        cutoff = datetime.now(self.ny_tz) - timedelta(days=days)
        original_count = len(self.queue)
        
        self.queue = [
            post for post in self.queue
            if post['status'] == 'pending' or 
            datetime.fromisoformat(post.get('posted_at') or post.get('failed_at') or post.get('cancelled_at', post['created_at'])) > cutoff
        ]
        
        removed = original_count - len(self.queue)
        if removed > 0:
            self._save_queue()
            self.logger.info(f"Cleaned up {removed} old posts")
