"""
Discord Bot Module V2
Multi-account support with instant and scheduled posting
"""

import os
import logging
import asyncio
import discord
from discord import app_commands
from discord.ext import commands, tasks
from discord.ui import View, Button
from typing import Dict, List, Optional
from datetime import datetime
import pytz
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

from google_drive_monitor import GoogleDriveMonitor
from ai_caption_generator import AICaptionGenerator
from safe_uploader import SafeMultiPlatformUploader
from account_manager import AccountManager
from scheduling_queue import SchedulingQueue
from retry_manager import RetryManager
from database import SessionLocal, ScheduledPost, Account, PlatformUploadAttempt, PostingHistory
from sqlalchemy import text, and_, func
from sqlalchemy.orm.attributes import flag_modified


class ScheduleView(View):
    """View with buttons to see full schedule and copy it"""
    
    def __init__(self, posts: List[Dict], username: str, ny_tz, bangkok_tz, bot_instance=None):
        super().__init__(timeout=300)  # 5 minute timeout
        self.posts = sorted(posts, key=lambda p: p['scheduled_at'])
        self.username = username
        self.ny_tz = ny_tz
        self.bangkok_tz = bangkok_tz
        self.bot_instance = bot_instance
        self.current_page = 0
        self.items_per_page = 15
    
    async def _show_page(self, interaction: discord.Interaction):
        """Show current page of schedule"""
        total_pages = (len(self.posts) + self.items_per_page - 1) // self.items_per_page
        start_idx = self.current_page * self.items_per_page
        end_idx = start_idx + self.items_per_page
        page_posts = self.posts[start_idx:end_idx]
        
        embed = discord.Embed(
            title=f"📅 Full Schedule: {self.username}",
            description=f"Page {self.current_page + 1}/{total_pages} • {len(self.posts)} total posts",
            color=discord.Color.blue()
        )
        
        for i, post in enumerate(page_posts, start_idx + 1):
            scheduled_time = datetime.fromisoformat(post['scheduled_at'])
            bangkok_time = scheduled_time.astimezone(self.bangkok_tz)
            ny_time = scheduled_time.astimezone(self.ny_tz)
            filename = post['filename']
            
            ny_str = ny_time.strftime('%I:%M %p (%b %d)')
            bangkok_str = bangkok_time.strftime('%I:%M %p (%b %d)')
            
            # Get platforms with emojis
            platform_emojis = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸', 'x': '𝕏', 'threads': '🧵'}
            platform_names = {'tiktok': 'TikTok', 'youtube': 'YouTube', 'instagram': 'Instagram', 'x': 'X', 'threads': 'Threads'}
            platforms = post.get('platforms', [])
            
            # Get platform-specific retry times if bot instance is available
            scheduled_post_id = post.get('id')
            platform_times = {}
            if self.bot_instance and scheduled_post_id and platforms:
                platform_times = self.bot_instance.get_platform_specific_times(scheduled_post_id, platforms)
            
            # Build platform display with individual times
            platform_time_parts = []
            has_different_times = False
            
            if platforms and platform_times:
                for p in platforms:
                    emoji = platform_emojis.get(p, '📱')
                    name = platform_names.get(p, p.title())
                    
                    platform_time = platform_times.get(p)
                    if platform_time:
                        has_different_times = True
                        platform_ny = platform_time.astimezone(self.ny_tz)
                        platform_bangkok = platform_time.astimezone(self.bangkok_tz)
                        ny_time_str = platform_ny.strftime('%I:%M %p')
                        bangkok_time_str = platform_bangkok.strftime('%I:%M %p')
                        platform_time_parts.append(f"{emoji} {name} (🇺🇸 {ny_time_str} • 🇹🇭 {bangkok_time_str})")
                    else:
                        platform_ny = scheduled_time.astimezone(self.ny_tz)
                        platform_bangkok = scheduled_time.astimezone(self.bangkok_tz)
                        ny_time_str = platform_ny.strftime('%I:%M %p')
                        bangkok_time_str = platform_bangkok.strftime('%I:%M %p')
                        platform_time_parts.append(f"{emoji} {name} (🇺🇸 {ny_time_str} • 🇹🇭 {bangkok_time_str})")
            elif platforms:
                platform_time_parts = [f"{platform_emojis.get(p, '📱')} {platform_names.get(p, p.title())}" for p in platforms]
            else:
                platform_time_parts = ["📱 All Platforms"]
            
            platform_str = ' • '.join(platform_time_parts)
            
            # Build value
            if has_different_times:
                value = (
                    f"**Main:** 🇺🇸 {ny_str} • 🇹🇭 {bangkok_str}\n"
                    f"**Platforms:** {platform_str}"
                )
            else:
                value = f"{platform_str}\n🇺🇸 {ny_str} • 🇹🇭 {bangkok_str}"
            
            embed.add_field(
                name=f"#{i} {filename}",
                value=value,
                inline=False
            )
        
        # Update view buttons based on page
        view = View(timeout=300)
        if self.current_page > 0:
            prev_button = Button(label="◀ Previous", style=discord.ButtonStyle.secondary)
            prev_button.callback = lambda i: self._previous_page(i)
            view.add_item(prev_button)
        
        if self.current_page < total_pages - 1:
            next_button = Button(label="Next ▶", style=discord.ButtonStyle.secondary)
            next_button.callback = lambda i: self._next_page(i)
            view.add_item(next_button)
        
        await interaction.response.edit_message(embed=embed, view=view)
    
    async def _previous_page(self, interaction: discord.Interaction):
        self.current_page -= 1
        await self._show_page(interaction)
    
    async def _next_page(self, interaction: discord.Interaction):
        self.current_page += 1
        await self._show_page(interaction)
    
    def _generate_copyable_text(self) -> str:
        """Generate copyable text format of full schedule"""
        # Group by day
        by_day = {}
        for post in self.posts:
            scheduled_time = datetime.fromisoformat(post['scheduled_at'])
            day_key = scheduled_time.strftime('%Y-%m-%d')
            if day_key not in by_day:
                by_day[day_key] = []
            by_day[day_key].append(post)
        
        # Build copyable text
        text_output = f"📅 Full Schedule: {self.username}\n"
        text_output += f"Total Posts: {len(self.posts)} | Days: {len(by_day)}\n"
        text_output += f"Generated: {datetime.now(self.ny_tz).strftime('%Y-%m-%d %I:%M %p ET')}\n\n"
        
        for day_key in sorted(by_day.keys()):
            day_posts = by_day[day_key]
            day_date = datetime.strptime(day_key, '%Y-%m-%d').strftime('%B %d, %Y (%A)')
            
            text_output += f"📅 {day_date} - {len(day_posts)} posts\n"
            text_output += "-" * 60 + "\n"
            
            for i, post in enumerate(day_posts, 1):
                scheduled_time = datetime.fromisoformat(post['scheduled_at'])
                bangkok_time = scheduled_time.astimezone(self.bangkok_tz)
                
                ny_time = scheduled_time.strftime('%I:%M %p')
                bk_time = bangkok_time.strftime('%I:%M %p')
                filename = post['filename']
                
                text_output += f"{i:2}. {ny_time} ET | {bk_time} BKK\n"
                text_output += f"    {filename}\n"
                text_output += f"    File: ...{post['drive_file_id'][:20]}\n"
            
            text_output += "\n"
        
        return text_output
    
    @discord.ui.button(label="View Full Schedule", style=discord.ButtonStyle.primary, emoji="📋")
    async def view_full_schedule(self, interaction: discord.Interaction, button: discord.ui.Button):
        """Show full schedule paginated"""
        await self._show_page(interaction)
    
    @discord.ui.button(label="Copy Schedule", style=discord.ButtonStyle.success, emoji="📋")
    async def copy_schedule(self, interaction: discord.Interaction, button: discord.ui.Button):
        """Generate copyable text format"""
        await interaction.response.defer()
        
        text_output = self._generate_copyable_text()
        
        # Discord has a 2000 char limit, so chunk if needed
        if len(text_output) <= 1900:
            await interaction.followup.send(f"```\n{text_output}\n```")
        else:
            # Send in chunks
            chunks = []
            current_chunk = "```\n"
            
            for line in text_output.split('\n'):
                if len(current_chunk) + len(line) + 10 > 1900:
                    current_chunk += "\n```"
                    chunks.append(current_chunk)
                    current_chunk = "```\n"
                current_chunk += line + "\n"
            
            if current_chunk != "```\n":
                current_chunk += "```"
                chunks.append(current_chunk)
            
            for chunk in chunks:
                await interaction.followup.send(chunk)


class ConfirmRemoveCTAView(View):
    """View with confirmation button for removing CTA"""
    
    def __init__(self, username: str, bot_instance):
        super().__init__(timeout=60)
        self.username = username
        self.bot_instance = bot_instance
        self.confirmed = False
    
    @discord.ui.button(label="Confirm Remove CTA", style=discord.ButtonStyle.danger, emoji="⚠️")
    async def confirm_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        """Handle confirmation button click"""
        await interaction.response.defer()
        
        try:
            db = SessionLocal()
            try:
                account = db.query(Account).filter(Account.username == self.username).first()
                if not account:
                    await interaction.followup.send(f"❌ Account **{self.username}** not found!")
                    return
                
                account.caption_cta = None
                db.commit()
                
                embed = discord.Embed(
                    title="✅ CTA Removed",
                    description=f"Removed CTA for **{self.username}**",
                    color=discord.Color.green()
                )
                embed.add_field(name="Account", value=self.username, inline=False)
                embed.add_field(name="Status", value="CTA cleared - captions will no longer include custom CTA", inline=False)
                
                await interaction.followup.send(embed=embed)
                self.confirmed = True
                
                self.bot_instance.logger.info(f"CTA removed for {self.username}")
                
            finally:
                db.close()
        except Exception as e:
            self.bot_instance.logger.error(f"Error removing CTA: {e}")
            await interaction.followup.send(f"❌ Error removing CTA: {str(e)}")
    
    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, emoji="❌")
    async def cancel_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        """Handle cancel button click"""
        await interaction.response.send_message("❌ CTA removal cancelled", ephemeral=True)
        self.stop()


class AutoRepostBotV2(commands.Bot):
    """Multi-account Discord bot with scheduling"""
    
    def __init__(self, config: Dict):
        """Initialize the bot"""
        intents = discord.Intents.default()
        intents.message_content = True
        
        super().__init__(command_prefix='!', intents=intents)
        
        self.config = config
        self.drive_monitor = GoogleDriveMonitor(config)
        self.caption_generator = AICaptionGenerator(config)
        self.uploader = SafeMultiPlatformUploader(config)
        
        self.account_manager = AccountManager()
        self.scheduling_queue = SchedulingQueue()
        
        self.monitoring_active = False
        self.notification_channel = None
        self.allowed_channel_id = None  # Disabled - commands work from any channel
        self.ny_tz = pytz.timezone('America/New_York')
        self.bangkok_tz = pytz.timezone('Asia/Bangkok')
        
        self.logger = logging.getLogger('AutoRepostBotV2')
        self.executor = ThreadPoolExecutor(max_workers=2)
        
        # Cache for fast autocomplete (updated every 60s)
        self._accounts_cache = []
        self._accounts_cache_time = 0
    
    def get_platform_specific_times(self, scheduled_post_id: str, platforms: List[str]) -> Dict[str, Optional[datetime]]:
        """Get platform-specific retry times from platform_upload_attempts table
        
        Args:
            scheduled_post_id: UUID of the scheduled post
            platforms: List of platform names
            
        Returns:
            Dict mapping platform -> retry_time (datetime or None if no retry scheduled)
        """
        platform_times = {}
        
        try:
            db = SessionLocal()
            try:
                for platform in platforms:
                    attempts = db.query(PlatformUploadAttempt).filter(
                        and_(
                            PlatformUploadAttempt.scheduled_post_id == scheduled_post_id,
                            PlatformUploadAttempt.platform == platform,
                            PlatformUploadAttempt.success == False
                        )
                    ).order_by(PlatformUploadAttempt.attempt_number.desc()).first()
                    
                    if attempts and attempts.error_reason and "Daily limit - rescheduled for" in attempts.error_reason:
                        try:
                            retry_time_str = attempts.error_reason.split("Daily limit - rescheduled for ")[1]
                            from dateutil import parser
                            retry_time = parser.isoparse(retry_time_str)
                            
                            if retry_time.tzinfo is None:
                                retry_time = self.bangkok_tz.localize(retry_time)
                            
                            platform_times[platform] = retry_time
                        except Exception as e:
                            self.logger.warning(f"Failed to parse retry time for {platform}: {e}")
                            platform_times[platform] = None
                    else:
                        platform_times[platform] = None
                        
            finally:
                db.close()
                
        except Exception as e:
            self.logger.error(f"Error querying platform-specific times: {e}")
            for platform in platforms:
                platform_times[platform] = None
        
        return platform_times
    
    def get_platform_retry_time(self, scheduled_post_id: str, platform: str, username: str = None, skip_reasons: Dict = None) -> Optional[datetime]:
        """Get retry time for a specific platform from platform_upload_attempts table or calculate it
        
        Args:
            scheduled_post_id: UUID of the scheduled post
            platform: Platform name
            username: Account username (optional, used for calculating retry time)
            skip_reasons: Dict of skip reasons (optional, used to detect daily limit skips)
            
        Returns:
            Retry datetime if found, None otherwise
        """
        try:
            db = SessionLocal()
            try:
                attempt = db.query(PlatformUploadAttempt).filter(
                    and_(
                        PlatformUploadAttempt.scheduled_post_id == scheduled_post_id,
                        PlatformUploadAttempt.platform == platform,
                        PlatformUploadAttempt.success == False
                    )
                ).order_by(PlatformUploadAttempt.attempt_number.desc()).first()
                
                if attempt and attempt.error_reason and "rescheduled for" in attempt.error_reason:
                    try:
                        # Parse ISO datetime from error_reason
                        # Format: "Daily limit - rescheduled for 2025-10-09T12:41:19+00:00"
                        retry_time_str = attempt.error_reason.split("rescheduled for ")[1]
                        from dateutil import parser
                        retry_time = parser.isoparse(retry_time_str)
                        
                        if retry_time.tzinfo is None:
                            retry_time = self.bangkok_tz.localize(retry_time)
                        
                        return retry_time
                    except Exception as e:
                        self.logger.warning(f"Failed to parse retry time for {platform}: {e}")
                        
            finally:
                db.close()
            
            # If no database record found but platform was skipped due to daily limit,
            # calculate retry time using account_manager
            if username and skip_reasons and platform in skip_reasons:
                skip_reason = skip_reasons[platform]
                if skip_reason and "daily limit" in skip_reason.lower():
                    retry_time = self.account_manager.get_next_available_slot(username, platform)
                    if retry_time:
                        self.logger.info(f"Calculated retry time for {platform} from account_manager: {retry_time.strftime('%Y-%m-%d %I:%M %p')}")
                        return retry_time
                
        except Exception as e:
            self.logger.error(f"Error querying retry time for {platform}: {e}")
            return None
    
    def format_platform_status(
        self, 
        platform_results: Dict, 
        requested_platforms: List[str] = None,
        scheduled_post_id: str = None,
        skip_reasons: Dict = None,
        attempt_numbers: Dict = None,
        username: str = None
    ) -> str:
        """Format platform results with emojis, URLs, and retry times
        
        Args:
            platform_results: {platform: {success: bool, url: str, error: str}}
            requested_platforms: List of ALL platforms that were requested (including skipped)
            scheduled_post_id: UUID of scheduled post to query retry times
            skip_reasons: {platform: skip_reason} for platforms skipped before upload
            attempt_numbers: {platform: attempt_number} for retry tracking
            username: Account username (used to calculate retry times for skipped platforms)
            
        Returns:
            Formatted string with emojis, platform status, and retry times
        """
        platform_emojis = {
            'tiktok': '🎵',
            'youtube': '📺',
            'instagram': '📸',
            'x': '𝕏',
            'threads': '🧵'
        }
        platform_names = {
            'tiktok': 'TikTok',
            'youtube': 'YouTube',
            'instagram': 'Instagram',
            'x': 'X',
            'threads': 'Threads'
        }
        
        status_lines = []
        
        # Use requested_platforms if provided, otherwise fall back to platform_results keys
        platforms_to_show = requested_platforms if requested_platforms else list(platform_results.keys())
        
        for platform in platforms_to_show:
            emoji = platform_emojis.get(platform, '📱')
            name = platform_names.get(platform, platform.title())
            
            # Check if platform has a result (was uploaded)
            result = platform_results.get(platform)
            
            if result and result.get('success'):
                # Platform uploaded successfully
                url = result.get('url', '')
                if url:
                    # URL-encode emojis but preserve existing percent-encoding
                    encoded_url = quote(url, safe=':/?#[]@!$&\'()*+,;=%')
                    status_lines.append(f"✅ **{name}** - Posted successfully - {encoded_url}")
                else:
                    status_lines.append(f"✅ **{name}** - Posted successfully")
            else:
                # Platform failed or was skipped
                # Get retry time from platform_upload_attempts (or calculate if not found)
                retry_time = None
                if scheduled_post_id:
                    retry_time = self.get_platform_retry_time(scheduled_post_id, platform, username, skip_reasons)
                
                # Determine error message
                if skip_reasons and platform in skip_reasons:
                    error = skip_reasons[platform]
                elif result:
                    error = result.get('error', 'Unknown error')
                else:
                    error = 'Skipped'
                
                # Format retry time
                retry_str = ''
                if retry_time:
                    retry_ny = retry_time.astimezone(self.ny_tz)
                    retry_bangkok = retry_time.astimezone(self.bangkok_tz)
                    retry_str = f" - will retry at 🇺🇸 {retry_ny.strftime('%I:%M %p')} • 🇹🇭 {retry_bangkok.strftime('%I:%M %p')}"
                
                # Format based on attempt number
                if attempt_numbers and platform in attempt_numbers:
                    attempt = attempt_numbers[platform]
                    if attempt >= 5:
                        status_lines.append(f"❌ **{name}** - Failed after 5 attempts ({error}){retry_str}")
                    else:
                        status_lines.append(f"⏳ **{name}** - {error}{retry_str}")
                else:
                    status_lines.append(f"❌ **{name}** - {error}{retry_str}")
        
        return '\n'.join(status_lines)
    
    async def username_autocomplete(self, interaction: discord.Interaction, current: str) -> List[app_commands.Choice[str]]:
        """Autocomplete function for username parameter - instant hardcoded response"""
        try:
            # HARDCODED list for instant response (no cache/DB overhead)
            usernames = ["aifunnymeme", "kreatorflow", "aibrainrottings", "aimemejunkiee", "Vivi", "Melanie", "aimoneyinfluence", "Ecomchicks", "Katie", "Lauren", "livestreamfailsai"]
            
            # Return max 10 choices for faster response
            if not current:
                return [app_commands.Choice(name=u, value=u) for u in usernames[:10]]
            
            # Simple filter - max 10 results
            current_lower = current.lower()
            filtered = [u for u in usernames if current_lower in u.lower()][:10]
            return [app_commands.Choice(name=u, value=u) for u in filtered]
        except Exception:
            # Ultimate fallback - return empty to avoid blocking
            return []
    
    async def platform_autocomplete(self, interaction: discord.Interaction, current: str) -> List[app_commands.Choice[str]]:
        """Autocomplete function for platform parameter - hardcoded, instant"""
        try:
            # Hardcoded list - no I/O, instant response
            platforms = [
                ('All Platforms', 'all'),
                ('TikTok', 'tiktok'),
                ('YouTube', 'youtube'),
                ('Instagram', 'instagram'),
                ('X (Twitter)', 'x'),
                ('Threads', 'threads')
            ]
            
            if not current:
                return [app_commands.Choice(name=name, value=value) for name, value in platforms]
            
            current_lower = current.lower()
            return [
                app_commands.Choice(name=name, value=value)
                for name, value in platforms
                if current_lower in name.lower() or current_lower in value.lower()
            ][:25]
        except Exception:
            # Ultimate fallback - return empty to avoid blocking
            return []
    
    async def filename_autocomplete(self, interaction: discord.Interaction, current: str) -> List[app_commands.Choice[str]]:
        """Autocomplete for filenames - DISABLED for performance (DB queries too slow for Discord's 100ms timeout)"""
        try:
            # Return empty list instantly - autocomplete disabled for performance
            # Users can type filename manually or use /scheduled to see their posts
            return []
        except Exception:
            return []
    
    async def setup_hook(self):
        """Setup hook to register slash commands"""
        
        @self.command(name='syncnow')
        async def sync_commands(ctx):
            """Force sync slash commands to this server (instant)"""
            if ctx.channel.id != self.allowed_channel_id:
                return
            
            try:
                self.tree.copy_global_to(guild=ctx.guild)
                synced = await self.tree.sync(guild=ctx.guild)
                await ctx.send(f'✅ Synced {len(synced)} slash commands to this server! Try typing `/` now and you should see parameter fields.')
                self.logger.info(f"Guild-specific sync completed: {len(synced)} commands")
            except Exception as e:
                await ctx.send(f'❌ Sync failed: {e}')
                self.logger.error(f"Sync error: {e}")
        
        @self.tree.command(name="schedule", description="Schedule videos from Google Drive link")
        @app_commands.describe(
            drive_link="Google Drive folder/file link",
            username="Upload-Post account username",
            platforms="Platforms to post to (default: all). Use 'all,-tiktok' to exclude TikTok, or 'instagram,youtube' for specific platforms",
            force="Update platforms if video is already scheduled (default: false)"
        )
        @app_commands.autocomplete(username=self.username_autocomplete, platforms=self.platform_autocomplete)
        async def schedule(interaction: discord.Interaction, drive_link: str, username: str, platforms: str = 'all', force: bool = False):
            # Defer IMMEDIATELY - before ANY logging or processing
            try:
                await interaction.response.defer()
            except Exception as e:
                self.logger.error(f"❌ Defer failed immediately: {e}")
                return  # Interaction expired - can't respond
            
            # Now safe to log
            self.logger.info(f"📥 SCHEDULE COMMAND: user={username}, platforms={platforms}")
            
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.followup.send(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            account = self.account_manager.get_account(username)
            if not account:
                await interaction.followup.send(f"❌ Account **{username}** not found. Use `/set_kpi {username} <limit>` first.")
                return
            
            # SMART PLATFORM CHECK: Query Upload-Post API for actually connected platforms
            loop = asyncio.get_event_loop()
            connected_platforms = await loop.run_in_executor(
                self.executor,
                self.uploader.get_connected_platforms,
                username
            )
            
            # Determine target platforms
            account_platforms = account.get('platforms', ['tiktok', 'youtube', 'instagram', 'x', 'threads'])
            
            # Filter to only connected platforms if we got a response from API
            if connected_platforms:
                original_platforms = account_platforms.copy()
                account_platforms = [p for p in account_platforms if p in connected_platforms]
                
                removed = set(original_platforms) - set(account_platforms)
                if removed:
                    self.logger.warning(f"⚠️ Upload-Post Detection: {username} has {removed} in bot config but NOT connected in Upload-Post!")
                    await interaction.followup.send(
                        f"⚠️ **Platform Connection Warning**\n\n"
                        f"The following platforms are in your bot config but **not connected** in Upload-Post:\n"
                        f"❌ {', '.join(removed)}\n\n"
                        f"✅ Will schedule to connected platforms only: {', '.join(account_platforms)}\n\n"
                        f"💡 Connect missing platforms at Upload-Post.com or update bot config with `/set_kpi`"
                    )
            if platforms == 'all':
                target_platforms = account_platforms
            else:
                # Parse comma-separated platforms with exclusion support
                # Examples: "tiktok,instagram" OR "all,-tiktok" OR "-tiktok,-instagram"
                parts = [p.strip().lower() for p in platforms.split(',')]
                
                # Separate includes and excludes
                include_platforms = []
                exclude_platforms = []
                use_all = False
                
                for part in parts:
                    if part == 'all':
                        use_all = True
                    elif part.startswith('-'):
                        # Exclusion: -tiktok means exclude TikTok
                        exclude_platforms.append(part[1:])
                    else:
                        include_platforms.append(part)
                
                # If any exclusions are present, start with all platforms
                if exclude_platforms and not include_platforms:
                    use_all = True
                
                if use_all:
                    # Start with all account platforms, then remove exclusions
                    target_platforms = [p for p in account_platforms if p not in exclude_platforms]
                    
                    # Validate exclusions are valid platform names
                    invalid_excludes = [p for p in exclude_platforms if p not in ['tiktok', 'youtube', 'instagram', 'x', 'threads']]
                    if invalid_excludes:
                        await interaction.followup.send(
                            f"❌ Unknown platform(s) to exclude: **{', '.join(invalid_excludes)}**\n"
                            f"Valid platforms: tiktok, youtube, instagram, x, threads\n\n"
                            f"💡 Example: `all,-tiktok` or `all,-tiktok,-instagram`"
                        )
                        return
                    
                    if not target_platforms:
                        await interaction.followup.send(
                            f"❌ You excluded all platforms! Nothing left to post to.\n"
                            f"Account platforms: {', '.join(account_platforms)}\n"
                            f"Excluded: {', '.join(exclude_platforms)}"
                        )
                        return
                else:
                    # Specific platforms requested
                    invalid_platforms = [p for p in include_platforms if p not in account_platforms]
                    if invalid_platforms:
                        await interaction.followup.send(
                            f"❌ Platform(s) **{', '.join(invalid_platforms)}** not enabled for **{username}**.\n"
                            f"Enabled platforms: {', '.join(account_platforms)}\n\n"
                            f"💡 Tip: Use 'all,-tiktok' to exclude TikTok, or 'instagram,youtube' for specific platforms"
                        )
                        return
                    target_platforms = include_platforms
            
            try:
                # Run blocking Google Drive operations in background thread
                loop = asyncio.get_event_loop()
                
                file_id = await loop.run_in_executor(
                    self.executor,
                    self.drive_monitor.extract_file_id_from_link,
                    drive_link
                )
                if not file_id:
                    await interaction.followup.send("❌ Invalid Drive link!")
                    return
                
                file_info = await loop.run_in_executor(
                    self.executor,
                    self.drive_monitor.get_file_info,
                    file_id
                )
                if not file_info:
                    await interaction.followup.send("❌ Could not access file!")
                    return
                
                if file_info.get('mimeType', '').startswith('application/vnd.google-apps.folder'):
                    videos = await loop.run_in_executor(
                        self.executor,
                        self.drive_monitor.get_videos_from_folder,
                        file_id
                    )
                    if not videos:
                        await interaction.followup.send("❌ No videos found in folder!")
                        return
                else:
                    videos = [file_info]
                
                file_ids = [v['id'] for v in videos]
                filenames = [v['name'] for v in videos]
                
                # DUPLICATE DETECTION: Check if any videos are already scheduled
                duplicates = []
                for fid, filename in zip(file_ids, filenames):
                    existing = self.scheduling_queue.check_duplicate(username, fid)
                    if existing:
                        duplicates.append((fid, filename, existing))
                
                if duplicates:
                    if force:
                        # FORCE mode: Update existing pending posts with new platforms
                        updated_count = 0
                        for fid, filename, existing in duplicates:
                            if existing.get('status') == 'pending':
                                # Update platforms for this pending post
                                success = self.scheduling_queue.update_post_platforms(username, fid, target_platforms)
                                if success:
                                    updated_count += 1
                                    self.logger.info(f"✅ Force-updated platforms for {filename} to {target_platforms}")
                        
                        if updated_count > 0:
                            platform_emojis = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸', 'x': '𝕏', 'threads': '🧵'}
                            platform_display = ' '.join([platform_emojis.get(p, '📱') for p in target_platforms])
                            await interaction.followup.send(
                                f"✅ **Force-updated {updated_count} video(s)**\n\n"
                                f"Updated platforms to: {platform_display}\n"
                                f"Account: **{username}**\n\n"
                                f"Use `/scheduled {username}` to view the updated queue."
                            )
                            return
                        else:
                            await interaction.followup.send(
                                f"⚠️ **No pending videos to update**\n\n"
                                f"The {len(duplicates)} duplicate video(s) are already posted (not pending).\n"
                                f"Force mode can only update **pending** scheduled posts."
                            )
                            return
                    else:
                        # Normal mode: Show duplicates and suggest force option
                        # STRICT character limit to prevent Discord 2000 char error 50035
                        base_msg = f"⚠️ **{len(duplicates)} Duplicate Video(s) Detected**\n\nThese videos are already scheduled for **{username}**:\n\n"
                        footer_msg = f"\n\n💡 **Tip:** Use `force:True` to update the platforms of pending videos.\nUse `/scheduled {username}` to view the full queue."
                        
                        # Build list conservatively - max 1400 chars for safety
                        duplicate_lines = []
                        char_count = 0
                        MAX_CHARS = 1400
                        
                        for fid, fname, existing in duplicates:
                            status = existing.get('status', 'unknown')
                            line = f"• {fname[:25]}... ({status})\n"
                            if char_count + len(line) > MAX_CHARS:
                                break
                            duplicate_lines.append(line.rstrip())
                            char_count += len(line)
                        
                        duplicate_msg = "\n".join(duplicate_lines)
                        remaining = len(duplicates) - len(duplicate_lines)
                        if remaining > 0:
                            duplicate_msg += f"\n...and {remaining} more duplicates"
                        
                        full_msg = base_msg + duplicate_msg + footer_msg
                        
                        # Final safety check - truncate if somehow still too long
                        if len(full_msg) > 1950:
                            full_msg = full_msg[:1947] + "..."
                        
                        await interaction.followup.send(full_msg)
                        return
                
                # Get minimum remaining across all platforms for scheduling
                # CRITICAL: Must count BOTH posted AND already-scheduled posts
                remaining_dict = self.account_manager.get_remaining_posts(username)
                
                # Count pending scheduled posts for today
                today_scheduled = self.scheduling_queue.count_scheduled_posts_today(username)
                
                if remaining_dict is None:
                    remaining_kpi = None  # Unlimited
                elif isinstance(remaining_dict, dict):
                    # Get minimum remaining across all platforms, then subtract already-scheduled
                    min_remaining = min(remaining_dict.values()) if remaining_dict else 0
                    remaining_kpi = max(0, min_remaining - today_scheduled)
                else:
                    remaining_kpi = max(0, remaining_dict - today_scheduled)
                
                self.logger.info(f"Scheduling for {username}: {len(videos)} videos, {remaining_kpi} slots available today ({today_scheduled} already scheduled), platforms: {target_platforms}")
                
                # Capture baseline count BEFORE scheduling
                loop = asyncio.get_event_loop()
                count_before = await loop.run_in_executor(
                    self.executor,
                    self.scheduling_queue.count_posts_for_username,
                    username
                )
                
                scheduled_posts = self.scheduling_queue.schedule_posts(username, file_ids, filenames, remaining_kpi, target_platforms)
                
                # Verify posts were saved by comparing delta
                count_after = await loop.run_in_executor(
                    self.executor,
                    self.scheduling_queue.count_posts_for_username,
                    username
                )
                
                expected_added = len(scheduled_posts)
                actual_added = count_after - count_before
                
                if expected_added > 0 and actual_added < expected_added:
                    await interaction.followup.send(
                        f"❌ **Schedule Save Failed**\n\n"
                        f"Expected to add {expected_added} videos but only {actual_added} were saved.\n"
                        f"Database had {count_before} posts before, {count_after} after.\n\n"
                        f"Please try again or use `/scheduled {username}` to check."
                    )
                    return
                
                if not scheduled_posts:
                    await interaction.followup.send(
                        f"⚠️ **No videos scheduled!**\n\n"
                        f"All {len(videos)} video(s) are already scheduled or posted for **{username}**.\n"
                        f"Use `/scheduled {username}` to check the current queue."
                    )
                    return
                
                skipped = len(videos) - len(scheduled_posts)
                
                today_posts = [p for p in scheduled_posts if p.get('scheduled_for_day') == 'today']
                tomorrow_posts = [p for p in scheduled_posts if p.get('scheduled_for_day') == 'tomorrow']
                
                # Show platform emojis
                platform_emojis = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸', 'x': '𝕏', 'threads': '🧵'}
                platform_display = ' '.join([platform_emojis.get(p, '📱') for p in target_platforms])
                
                embed = discord.Embed(
                    title=f"✅ Scheduled and verified {actual_added} Video(s)",
                    description=f"Account: **{username}**\nPlatforms: {platform_display}\n📊 Queue: {count_before} → {count_after} posts" + (f"\n⚠️ Skipped {skipped} duplicate(s)" if skipped > 0 else ""),
                    color=discord.Color.blue()
                )
                
                if today_posts:
                    first_today = datetime.fromisoformat(today_posts[0]['scheduled_at'])
                    bangkok_time = first_today.astimezone(self.bangkok_tz)
                    embed.add_field(
                        name=f"📅 Today ({len(today_posts)} video{'s' if len(today_posts) > 1 else ''})",
                        value=f"🇺🇸 NY: {first_today.strftime('%I:%M %p')}\n🇹🇭 Bangkok: {bangkok_time.strftime('%I:%M %p')}",
                        inline=False
                    )
                
                if tomorrow_posts:
                    embed.add_field(
                        name=f"📅 Tomorrow ({len(tomorrow_posts)} video{'s' if len(tomorrow_posts) > 1 else ''})",
                        value=f"Starting at 9:00 AM (KPI limit reached for today)",
                        inline=False
                    )
                
                # Limit display to prevent Discord 2000 char limit - very conservative
                MAX_DISPLAY = 2 if len(scheduled_posts) > 5 else 3
                
                for i, post in enumerate(scheduled_posts[:MAX_DISPLAY], 1):
                    scheduled_time = datetime.fromisoformat(post['scheduled_at'])
                    ny_str = scheduled_time.strftime('%I:%M %p %b %d')
                    day_emoji = "📍" if post.get('scheduled_for_day') == 'today' else "📆"
                    embed.add_field(
                        name=f"{day_emoji} {post['filename'][:20]}...",
                        value=f"🇺🇸 {ny_str}",
                        inline=True
                    )
                
                if len(scheduled_posts) > MAX_DISPLAY:
                    remaining = len(scheduled_posts) - MAX_DISPLAY
                    embed.add_field(
                        name="📋 View Full Schedule", 
                        value=f"...and {remaining} more. Use `/scheduled {username}` to see all.",
                        inline=False
                    )
                
                await interaction.followup.send(embed=embed)
                
            except Exception as e:
                self.logger.error(f"Schedule error: {e}")
                # Truncate error to prevent Discord 2000 char limit
                error_msg = str(e)[:1500] if len(str(e)) > 1500 else str(e)
                await interaction.followup.send(f"❌ Error: {error_msg}")
        
        @self.tree.command(name="check_video", description="Debug: Check if a video is already scheduled")
        @app_commands.describe(
            drive_link="Google Drive file link to check",
            username="Account username to check for"
        )
        @app_commands.autocomplete(username=self.username_autocomplete)
        async def check_video(interaction: discord.Interaction, drive_link: str, username: str):
            await interaction.response.defer()
            
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.followup.send(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            try:
                loop = asyncio.get_event_loop()
                file_id = await loop.run_in_executor(
                    self.executor,
                    self.drive_monitor.extract_file_id_from_link,
                    drive_link
                )
                
                if not file_id:
                    await interaction.followup.send("❌ Invalid Drive link!")
                    return
                
                # Get file info to fetch filename
                file_info = await loop.run_in_executor(
                    self.executor,
                    self.drive_monitor.get_file_info,
                    file_id
                )
                filename = file_info.get('name') if file_info else None
                
                # Check duplicate status
                result = self.scheduling_queue.is_file_already_scheduled_or_posted(file_id, username, None, filename)
                
                if result['exists']:
                    await interaction.followup.send(
                        f"🔍 **Video Check Results**\n\n"
                        f"**File ID:** `{file_id}`\n"
                        f"**Status:** Already {result.get('status', 'unknown')}\n"
                        f"**Account:** {result.get('username', 'N/A')}\n"
                        f"**Is Conflict:** {result.get('is_conflict', False)}\n"
                        f"**Message:** {result.get('message', 'N/A')}"
                    )
                else:
                    await interaction.followup.send(
                        f"✅ **Video is available!**\n\n"
                        f"**File ID:** `{file_id}`\n"
                        f"This video is NOT scheduled or posted for **{username}**.\n"
                        f"You can schedule it now!"
                    )
            except Exception as e:
                self.logger.error(f"Check video error: {e}")
                await interaction.followup.send(f"❌ Error: {str(e)}")
        
        @self.tree.command(name="instantpost", description="Post video immediately")
        @app_commands.describe(
            drive_link="Google Drive file link",
            username="Upload-Post account username (type manually: aifunnymeme, kreatorflow, etc.)",
            platforms="Platforms to post to (default: all). Use 'all,-tiktok' to exclude TikTok, or 'instagram,youtube' for specific platforms"
        )
        async def instantpost(interaction: discord.Interaction, drive_link: str, username: str, platforms: str = 'all'):
            # CRITICAL: Defer IMMEDIATELY before any other logic to prevent Discord timeout
            await interaction.response.defer()
            
            # Log command invocation
            self.logger.info(f"📤 /instantpost CALLED: user={interaction.user}, username={username}, platforms={platforms}, link={drive_link[:50]}...")
            
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.followup.send(f"⚠️ Please use commands in <#{self.allowed_channel_id}>")
                return
            
            account = self.account_manager.get_account(username)
            if not account:
                await interaction.followup.send(f"❌ Account **{username}** not found. Use `/set_kpi {username} <limit>` first.")
                return
            
            # Parse platforms with exclusion support (same logic as /schedule)
            account_platforms = account.get('platforms', ['tiktok', 'youtube', 'instagram', 'x', 'threads'])
            
            if platforms == 'all':
                target_platforms = account_platforms
            else:
                # Parse comma-separated platforms with exclusion support
                parts = [p.strip().lower() for p in platforms.split(',')]
                
                include_platforms = []
                exclude_platforms = []
                use_all = False
                
                for part in parts:
                    if part == 'all':
                        use_all = True
                    elif part.startswith('-'):
                        exclude_platforms.append(part[1:])
                    else:
                        include_platforms.append(part)
                
                if exclude_platforms and not include_platforms:
                    use_all = True
                
                if use_all:
                    target_platforms = [p for p in account_platforms if p not in exclude_platforms]
                    
                    invalid_excludes = [p for p in exclude_platforms if p not in ['tiktok', 'youtube', 'instagram', 'x', 'threads']]
                    if invalid_excludes:
                        await interaction.followup.send(
                            f"❌ Unknown platform(s) to exclude: **{', '.join(invalid_excludes)}**\n"
                            f"Valid platforms: tiktok, youtube, instagram, x, threads\n\n"
                            f"💡 Example: `all,-tiktok` or `-tiktok,-instagram`"
                        )
                        return
                    
                    if not target_platforms:
                        await interaction.followup.send(
                            f"❌ You excluded all platforms! Nothing left to post to.\n"
                            f"Account platforms: {', '.join(account_platforms)}\n"
                            f"Excluded: {', '.join(exclude_platforms)}"
                        )
                        return
                else:
                    invalid_platforms = [p for p in include_platforms if p not in account_platforms]
                    if invalid_platforms:
                        await interaction.followup.send(
                            f"❌ Platform(s) **{', '.join(invalid_platforms)}** not enabled for **{username}**.\n"
                            f"Enabled platforms: {', '.join(account_platforms)}\n\n"
                            f"💡 Tip: Use 'all,-tiktok' to exclude TikTok, or 'instagram,youtube' for specific platforms"
                        )
                        return
                    target_platforms = include_platforms
            blocked_platforms = []
            allowed_platforms = []
            
            for p in target_platforms:
                if self.account_manager.can_post(username, p):
                    allowed_platforms.append(p)
                else:
                    blocked_platforms.append(p)
            
            if not allowed_platforms:
                status = self.account_manager.get_kpi_status(username)
                kpi_msg = "\n".join([f"{p.capitalize()}: {status['platforms'][p]['posts']}/{status['platforms'][p]['limit']}" for p in blocked_platforms])
                await interaction.followup.send(f"❌ **{username}** has reached KPI limit for all selected platforms!\n\n{kpi_msg}")
                return
            
            if blocked_platforms:
                await interaction.followup.send(f"⚠️ Skipping {', '.join(blocked_platforms)} - KPI limit reached. Posting to: {', '.join(allowed_platforms)}")
            
            try:
                file_id = self.drive_monitor.extract_file_id_from_link(drive_link)
                if not file_id:
                    await interaction.followup.send("❌ Invalid Drive link!")
                    return
                
                file_info = self.drive_monitor.get_file_info(file_id)
                if not file_info:
                    await interaction.followup.send("❌ Could not access file!")
                    return
                
                if file_info.get('mimeType', '').startswith('application/vnd.google-apps.folder'):
                    videos = self.drive_monitor.get_videos_from_folder(file_id)
                    if not videos:
                        await interaction.followup.send("❌ No videos found in folder!")
                        return
                    video = videos[0]
                else:
                    video = file_info
                
                filename = video['name']
                video_file_id = video['id']
                
                # Check if video is in Posted folder
                parent_folder_id = video.get('parents', [None])[0]
                if parent_folder_id:
                    parent_folder_info = self.drive_monitor.get_file_info(parent_folder_id)
                    if parent_folder_info and 'Posted' in parent_folder_info.get('name', ''):
                        await interaction.followup.send(f"⚠️ **Video is in 'Posted' folder!**\nThis video may have been posted before. Continue anyway?")
                
                # Check if already posted
                duplicate_result = self.scheduling_queue.is_file_already_scheduled_or_posted(
                    video_file_id, username, allowed_platforms, filename
                )
                
                if duplicate_result['exists']:
                    await interaction.followup.send(
                        f"⚠️ **Warning:** {duplicate_result['message']}\n"
                        f"Status: {duplicate_result.get('status', 'unknown')}\n"
                        f"Continuing with instant post..."
                    )
                
                # Create or update scheduled post record for tracking
                from database.models import ScheduledPost, Account
                from sqlalchemy import text
                
                self.logger.info(f"📝 STEP 1: Creating/updating database record for {filename}")
                db = SessionLocal()
                scheduled_post_id = None
                try:
                    db_account = db.query(Account).filter(Account.username == username).first()
                    if not db_account:
                        self.logger.error(f"❌ Account {username} not found in database!")
                        await interaction.followup.send(f"❌ Account **{username}** not found in database!")
                        return
                    
                    self.logger.info(f"✅ Found account: {username}, ID={db_account.id}")
                    
                    # Check if record already exists (to avoid unique constraint violation)
                    existing_post = db.query(ScheduledPost).filter(
                        ScheduledPost.account_id == db_account.id,
                        ScheduledPost.drive_file_id == video_file_id
                    ).first()
                    
                    if existing_post:
                        # Update existing record for instant post
                        self.logger.info(f"📝 Found existing record ID={existing_post.id}, updating for instant post")
                        existing_post.filename = filename
                        existing_post.scheduled_at = datetime.utcnow()
                        existing_post.status = 'processing'
                        existing_post.platforms = allowed_platforms
                        existing_post.posted_at = None
                        existing_post.processing_started_at = None
                        db.commit()
                        db.refresh(existing_post)
                        scheduled_post_id = existing_post.id
                        self.logger.info(f"✅ STEP 1 COMPLETE: Updated existing post record ID={scheduled_post_id}")
                    else:
                        # Create new record
                        new_post = ScheduledPost(
                            account_id=db_account.id,
                            drive_file_id=video_file_id,
                            filename=filename,
                            scheduled_at=datetime.utcnow(),
                            status='processing',
                            platforms=allowed_platforms
                        )
                        db.add(new_post)
                        db.commit()
                        db.refresh(new_post)
                        scheduled_post_id = new_post.id
                        self.logger.info(f"✅ STEP 1 COMPLETE: Created new post record ID={scheduled_post_id}, file={filename}, platforms={allowed_platforms}")
                except Exception as e:
                    self.logger.exception(f"❌ STEP 1 FAILED: Database error creating/updating post record")
                    db.rollback()
                    await interaction.followup.send(f"❌ Database error: {str(e)}")
                    return
                finally:
                    db.close()
                
                downloads_dir = self.config['storage']['downloads_dir']
                video_path = os.path.join(downloads_dir, filename)
                
                await interaction.followup.send(f"⬇️ Downloading: **{filename}**...")
                self.logger.info(f"⬇️ STEP 2: Downloading video from Drive, file_id={video_file_id}, dest={video_path}")
                
                # Get account folder_id for scoped file search during refresh
                folder_id = account.get('folder_id') or account.get('drive_folder_id')
                
                # Download video with automatic file ID refresh for stale IDs
                try:
                    result = self.drive_monitor.download_video(video_file_id, video_path, filename, folder_id)
                    
                    # If file ID was refreshed, update database with fresh ID
                    if result.get('success') and result.get('id_refreshed'):
                        new_file_id = result['file_id']
                        self.logger.info(f"File ID was stale. Updated with fresh ID: {new_file_id}")
                        
                        # Update scheduled post with fresh file ID
                        with SessionLocal() as db:
                            scheduled_post = db.query(ScheduledPost).filter(
                                ScheduledPost.id == scheduled_post_id
                            ).first()
                            if scheduled_post:
                                scheduled_post.drive_file_id = new_file_id
                                db.commit()
                                self.logger.info(f"Updated scheduled post {scheduled_post_id} with fresh file ID: {new_file_id}")
                    
                    if not result.get('success'):
                        self.logger.error(f"❌ STEP 2 FAILED: Download returned success=False, result={result}")
                        self.scheduling_queue.mark_as_failed(scheduled_post_id, "Download failed")
                        await interaction.followup.send("❌ Failed to download video!")
                        return
                    
                    self.logger.info(f"✅ STEP 2 COMPLETE: Video downloaded successfully to {video_path}")
                except Exception as e:
                    self.logger.exception(f"❌ STEP 2 FAILED: Exception during download")
                    self.scheduling_queue.mark_as_failed(scheduled_post_id, f"Download exception: {str(e)}")
                    await interaction.followup.send(f"❌ Download error: {str(e)}")
                    return
                
                await interaction.followup.send("🎨 Generating AI caption...")
                self.logger.info(f"🎨 STEP 3: Generating AI captions for {filename}")
                
                db = SessionLocal()
                caption_cta = None
                try:
                    account_obj = db.query(Account).filter(Account.username == username).first()
                    if account_obj:
                        caption_cta = account_obj.caption_cta
                finally:
                    db.close()
                
                try:
                    captions = self.caption_generator.generate_all_platform_captions(video_path, username, caption_cta)
                    self.logger.info(f"✅ STEP 3 COMPLETE: Generated captions for platforms: {list(captions.keys())}")
                except Exception as e:
                    self.logger.exception(f"❌ STEP 3 FAILED: Caption generation error")
                    self.scheduling_queue.mark_as_failed(scheduled_post_id, f"Caption generation failed: {str(e)}")
                    await interaction.followup.send(f"❌ Caption generation error: {str(e)}")
                    return
                
                if platform != 'all':
                    await interaction.followup.send(f"📤 Uploading to {platform.upper()}...")
                else:
                    await interaction.followup.send("📤 Uploading to platforms...")
                
                self.logger.info(f"📤 STEP 4: Uploading to platforms: {allowed_platforms}")
                # Use per-platform tracking system
                try:
                    result = self.uploader.upload_video(
                        video_path, 
                        captions, 
                        username, 
                        allowed_platforms,
                        video_file_id,
                        scheduled_post_id
                    )
                    self.logger.info(f"✅ STEP 4 COMPLETE: Upload finished, result={result}")
                except Exception as e:
                    self.logger.exception(f"❌ STEP 4 FAILED: Upload exception")
                    self.scheduling_queue.mark_as_failed(scheduled_post_id, f"Upload exception: {str(e)}")
                    await interaction.followup.send(f"❌ Upload error: {str(e)}")
                    return
                
                successful_platforms = result.get('successful_platforms', [])
                failed_platforms = result.get('failed_platforms', [])
                platform_results = result.get('platform_results', {})
                
                if successful_platforms:
                    # Check if all platforms succeeded
                    if len(successful_platforms) == len(allowed_platforms):
                        self.scheduling_queue.mark_as_posted(scheduled_post_id)
                        self.account_manager.record_post(username, successful_platforms)
                        
                        await interaction.followup.send(f"✅ **Posted successfully to ALL platforms: {', '.join(successful_platforms)}**")
                        
                        # Show platform URLs
                        for platform_name in successful_platforms:
                            platform_result = platform_results.get(platform_name, {})
                            video_url = platform_result.get('url')
                            if video_url:
                                emoji = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸', 'x': '𝕏', 'threads': '🧵'}.get(platform_name, '📱')
                                await interaction.followup.send(f"{emoji} {platform_name.capitalize()}: {video_url}")
                        
                        # Move to Posted folder
                        parent_folder_id = video.get('parents', [None])[0]
                        if parent_folder_id:
                            posted_folder_id = self.drive_monitor.get_or_create_posted_folder(parent_folder_id)
                            move_success = self.drive_monitor.move_file_to_folder(video_file_id, posted_folder_id)
                            if move_success:
                                await interaction.followup.send(f"📁 Moved video to 'Posted' folder")
                            else:
                                self.logger.error(f"❌ Failed to move {video.get('name', 'video')} to Posted folder - file will stay in current location")
                                await interaction.followup.send(f"⚠️ Video posted successfully but failed to move to 'Posted' folder")
                    else:
                        # Partial success - mark as partial and set up retries
                        self.scheduling_queue.mark_post_partial(
                            scheduled_post_id,
                            successful_platforms,
                            [{'platform': p.get('platform') if isinstance(p, dict) else p} for p in failed_platforms]
                        )
                        self.account_manager.record_post(username, successful_platforms)
                        
                        await interaction.followup.send(
                            f"⚠️ **Partial Success**\n"
                            f"✅ Posted to: {', '.join(successful_platforms)}\n"
                            f"❌ Failed: {', '.join([p.get('platform') if isinstance(p, dict) else p for p in failed_platforms])}\n\n"
                            f"🔄 Failed platforms will be retried automatically"
                        )
                        
                        # Show successful URLs
                        for platform_name in successful_platforms:
                            platform_result = platform_results.get(platform_name, {})
                            video_url = platform_result.get('url')
                            if video_url:
                                emoji = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸', 'x': '𝕏', 'threads': '🧵'}.get(platform_name, '📱')
                                await interaction.followup.send(f"✅ {emoji} {platform_name.capitalize()}: {video_url}")
                        
                        # Show failed reasons with normalized errors and retry info
                        for failed in failed_platforms:
                            if isinstance(failed, dict):
                                p_name = failed.get('platform', 'unknown')
                                p_result = platform_results.get(p_name, {})
                                error = p_result.get('error', 'Unknown error')
                                attempt = failed.get('attempt', 1)
                                
                                # Normalize error message
                                normalized = self.uploader._normalize_error(p_name, error)
                                user_friendly_error = normalized['user_message']
                                
                                emoji = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸', 'x': '𝕏', 'threads': '🧵'}.get(p_name, '📱')
                                
                                # Check if permanent failure (attempt >= 5)
                                if attempt >= 5:
                                    retry_str = "🔄 Will auto-reschedule for 24h later (infinite retries)"
                                    icon = "🔄"
                                else:
                                    # Calculate retry time
                                    from retry_manager import RetryManager
                                    backoff = RetryManager.calculate_backoff_delay(attempt)
                                    hours = int(backoff.total_seconds() // 3600)
                                    minutes = int((backoff.total_seconds() % 3600) // 60)
                                    
                                    if hours > 0:
                                        retry_str = f"Will retry in {hours}h {minutes}m"
                                    elif minutes > 0:
                                        retry_str = f"Will retry in {minutes} minutes"
                                    else:
                                        retry_str = "Will retry soon"
                                    
                                    icon = "⏰"
                                
                                await interaction.followup.send(f"{icon} {emoji} {p_name.capitalize()}: {user_friendly_error} • {retry_str}")
                    
                    status = self.account_manager.get_kpi_status(username)
                    # Show per-platform KPI summary
                    kpi_summary = []
                    for p, pstatus in status['platforms'].items():
                        emoji = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸', 'x': '𝕏', 'threads': '🧵'}.get(p, '📱')
                        if pstatus['limit'] == 'Unlimited':
                            kpi_summary.append(f"{emoji}{pstatus['posts']}")
                        else:
                            kpi_summary.append(f"{emoji}{pstatus['posts']}/{pstatus['limit']}")
                    await interaction.followup.send(f"📊 24-Hour KPI: {' | '.join(kpi_summary)}")
                else:
                    # Complete failure
                    self.scheduling_queue.mark_as_failed(scheduled_post_id, "All platforms failed")
                    
                    await interaction.followup.send(f"❌ **Upload failed to all platforms**")
                    
                    # Show failure reasons with normalized errors and retry info
                    for failed in failed_platforms:
                        if isinstance(failed, dict):
                            p_name = failed.get('platform', 'unknown')
                            p_result = platform_results.get(p_name, {})
                            error = p_result.get('error', 'Unknown error')
                            attempt = failed.get('attempt', 1)
                            
                            # Normalize error message
                            normalized = self.uploader._normalize_error(p_name, error)
                            user_friendly_error = normalized['user_message']
                            
                            emoji = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸', 'x': '𝕏', 'threads': '🧵'}.get(p_name, '📱')
                            
                            # Check if permanent failure (attempt >= 5)
                            if attempt >= 5:
                                retry_str = "🔄 Will auto-reschedule for 24h later (infinite retries)"
                                icon = "🔄"
                            else:
                                # Calculate retry time
                                from retry_manager import RetryManager
                                backoff = RetryManager.calculate_backoff_delay(attempt)
                                hours = int(backoff.total_seconds() // 3600)
                                minutes = int((backoff.total_seconds() % 3600) // 60)
                                
                                if hours > 0:
                                    retry_str = f"Will retry in {hours}h {minutes}m"
                                elif minutes > 0:
                                    retry_str = f"Will retry in {minutes} minutes"
                                else:
                                    retry_str = "Will retry soon"
                                
                                icon = "⏰"
                            
                            await interaction.followup.send(f"{icon} {emoji} {p_name.capitalize()}: {user_friendly_error} • {retry_str}")
                
                try:
                    os.remove(video_path)
                except:
                    pass
                    
            except Exception as e:
                self.logger.error(f"Instant post error: {e}")
                await interaction.followup.send(f"❌ Error: {str(e)}")
        
        @self.tree.command(name="kpi", description="View KPI status for an account")
        @app_commands.describe(username="Account username (leave empty for all accounts)")
        @app_commands.autocomplete(username=self.username_autocomplete)
        async def kpi(interaction: discord.Interaction, username: Optional[str] = None):
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            if username:
                status = self.account_manager.get_kpi_status(username)
                if not status:
                    await interaction.followup.send(f"❌ Account **{username}** not found.", ephemeral=True)
                    return
                
                color = discord.Color.green() if status['can_post'] else discord.Color.red()
                
                embed = discord.Embed(
                    title=f"📊 KPI Status: {username} (Per Platform - 24h Rolling)",
                    color=color
                )
                
                # Per-platform breakdown
                platform_emojis = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸', 'x': '𝕏', 'threads': '🧵'}
                for platform, pstatus in status['platforms'].items():
                    emoji = platform_emojis.get(platform, '📱')
                    platform_name = platform.capitalize()
                    if pstatus['limit'] == 'Unlimited':
                        value = f"{pstatus['posts']} posts • Unlimited ✅"
                    else:
                        value = f"{pstatus['posts']}/{pstatus['limit']} • {pstatus['remaining']} remaining"
                        if pstatus['can_post']:
                            value += " ✅"
                        else:
                            value += " ❌"
                    embed.add_field(name=f"{emoji} {platform_name}", value=value, inline=False)
                
                # Summary
                embed.add_field(
                    name="📈 Total Posts (All Platforms)",
                    value=f"{status['total_posts']} posts in last 24 hours",
                    inline=False
                )
                
                await interaction.followup.send(embed=embed)
            else:
                accounts = self.account_manager.list_accounts()
                if not accounts:
                    await interaction.followup.send("📭 No accounts configured yet.", ephemeral=True)
                    return
                
                embed = discord.Embed(title="📊 All Account KPIs (Per Platform)", color=discord.Color.blue())
                
                for acc in accounts:
                    status = self.account_manager.get_kpi_status(acc)
                    # Build summary line
                    platform_summary = []
                    for platform, pstatus in status['platforms'].items():
                        emoji = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸', 'x': '𝕏'}.get(platform, '📱')
                        if pstatus['limit'] == 'Unlimited':
                            platform_summary.append(f"{emoji}{pstatus['posts']}")
                        else:
                            platform_summary.append(f"{emoji}{pstatus['posts']}/{pstatus['limit']}")
                    
                    value = " | ".join(platform_summary) + f"\nTotal: {status['total_posts']} posts"
                    embed.add_field(name=acc, value=value, inline=False)
                
                await interaction.followup.send(embed=embed)
        
        @self.tree.command(name="set_kpi", description="Set daily post limit for an account (0 = unlimited)")
        @app_commands.describe(
            username="Account username",
            limit="Daily post limit (0 for unlimited, 1-100 for limit)"
        )
        async def set_kpi(interaction: discord.Interaction, username: str, limit: int):
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            if limit < 0 or limit > 100:
                await interaction.response.send_message("❌ KPI limit must be between 0 (unlimited) and 100", ephemeral=True)
                return
            
            kpi_value = None if limit == 0 else limit
            self.account_manager.add_account(username, kpi_value)
            
            limit_text = "Unlimited" if limit == 0 else f"{limit} posts"
            
            embed = discord.Embed(
                title="✅ KPI Limit Set",
                description=f"Account: **{username}**\nDaily Limit: **{limit_text}**",
                color=discord.Color.green()
            )
            await interaction.response.send_message(embed=embed)
        
        @self.tree.command(name="set_uploadpost_profile", description="Set Upload-Post profile name for an account")
        @app_commands.describe(
            username="Bot account username",
            uploadpost_profile="Upload-Post profile name (exact match from Upload-Post.com)"
        )
        @app_commands.autocomplete(username=self.username_autocomplete)
        async def set_uploadpost_profile(interaction: discord.Interaction, username: str, uploadpost_profile: str):
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            account = self.account_manager.get_account(username)
            if not account:
                await interaction.followup.send(f"❌ Account **{username}** not found. Use `/set_kpi {username} <limit>` first.")
                return
            
            try:
                db_session = SessionLocal()
                try:
                    db_session.execute(
                        text("UPDATE accounts SET uploadpost_profile_name = :profile WHERE username = :username"),
                        {"profile": uploadpost_profile, "username": username}
                    )
                    db_session.commit()
                finally:
                    db_session.close()
                
                self.account_manager._load_accounts()
                
                embed = discord.Embed(
                    title="✅ Upload-Post Profile Set",
                    description=f"Account: **{username}**\nUpload-Post Profile: **{uploadpost_profile}**\n\n"
                                f"Videos will now be posted using this Upload-Post profile.",
                    color=discord.Color.green()
                )
                await interaction.followup.send(embed=embed)
                self.logger.info(f"Upload-Post profile set: {username} → {uploadpost_profile}")
            
            except Exception as e:
                self.logger.error(f"Set profile error: {e}")
                await interaction.followup.send(f"❌ Error setting profile: {str(e)}")
        
        @self.tree.command(name="renameaccount", description="Rename an account (fixes typos)")
        @app_commands.describe(
            old_username="Current account username (typo)",
            new_username="New account username (correct)"
        )
        @app_commands.autocomplete(old_username=self.username_autocomplete)
        async def renameaccount(interaction: discord.Interaction, old_username: str, new_username: str):
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            # Check if old account exists
            old_account = self.account_manager.get_account(old_username)
            if not old_account:
                await interaction.followup.send(f"❌ Account **{old_username}** not found!")
                return
            
            # Check if new username already exists
            existing_account = self.account_manager.get_account(new_username)
            if existing_account:
                await interaction.followup.send(f"❌ Account **{new_username}** already exists! Please choose a different name.")
                return
            
            # Rename in database
            try:
                db_session = SessionLocal()
                try:
                    # Update accounts table
                    db_session.execute(
                        text("UPDATE accounts SET username = :new_username WHERE username = :old_username"),
                        {"new_username": new_username, "old_username": old_username}
                    )
                    
                    # Update scheduled_posts table
                    db_session.execute(
                        text("UPDATE scheduled_posts SET username = :new_username WHERE username = :old_username"),
                        {"new_username": new_username, "old_username": old_username}
                    )
                    
                    # Update posting_history table
                    db_session.execute(
                        text("UPDATE posting_history SET username = :new_username WHERE username = :old_username"),
                        {"new_username": new_username, "old_username": old_username}
                    )
                    
                    # Update rolling_metrics table
                    db_session.execute(
                        text("UPDATE rolling_metrics SET username = :new_username WHERE username = :old_username"),
                        {"new_username": new_username, "old_username": old_username}
                    )
                    
                    db_session.commit()
                finally:
                    db_session.close()
                
                # Reload account manager cache
                self.account_manager._load_accounts()
                
                embed = discord.Embed(
                    title="✅ Account Renamed",
                    description=f"**{old_username}** → **{new_username}**\n\nAll scheduled posts and history updated!",
                    color=discord.Color.green()
                )
                await interaction.followup.send(embed=embed)
                self.logger.info(f"Account renamed: {old_username} → {new_username}")
            
            except Exception as e:
                self.logger.error(f"Rename error: {e}")
                await interaction.followup.send(f"❌ Error renaming account: {str(e)}")
        
        @self.tree.command(name="delete_account", description="Delete an account and all its data (PERMANENT)")
        @app_commands.describe(
            username="Account username to delete",
            confirm="Type DELETE to confirm (prevents accidents)"
        )
        @app_commands.autocomplete(username=self.username_autocomplete)
        async def delete_account(interaction: discord.Interaction, username: str, confirm: str):
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            # Check if account exists
            account = self.account_manager.get_account(username)
            if not account:
                await interaction.followup.send(f"❌ Account **{username}** not found!")
                return
            
            # Require DELETE confirmation
            if confirm != "DELETE":
                await interaction.followup.send(f"❌ Please type `DELETE` exactly to confirm deletion of **{username}**")
                return
            
            # Get stats before deletion
            try:
                db_session = SessionLocal()
                try:
                    # Count scheduled posts
                    scheduled_count = db_session.execute(
                        text("SELECT COUNT(*) FROM scheduled_posts WHERE account_id = (SELECT id FROM accounts WHERE username = :username)"),
                        {"username": username}
                    ).scalar()
                    
                    # Delete account (CASCADE will delete all related records)
                    db_session.execute(
                        text("DELETE FROM accounts WHERE username = :username"),
                        {"username": username}
                    )
                    
                    db_session.commit()
                finally:
                    db_session.close()
                
                # Reload account manager cache
                self.account_manager._load_accounts()
                
                embed = discord.Embed(
                    title="🗑️ Account Deleted",
                    description=f"**{username}** and all associated data permanently deleted:\n"
                                f"• {scheduled_count} scheduled post(s)\n"
                                f"• All posting history\n"
                                f"• All metrics",
                    color=discord.Color.red()
                )
                await interaction.followup.send(embed=embed)
                self.logger.info(f"Account deleted: {username} ({scheduled_count} scheduled posts)")
            
            except Exception as e:
                self.logger.error(f"Delete account error: {e}")
                await interaction.followup.send(f"❌ Error deleting account: {str(e)}")
        
        @self.tree.command(name="diagnostics", description="Test all API keys and connections")
        async def diagnostics(interaction: discord.Interaction):
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            embed = discord.Embed(
                title="🔍 System Diagnostics",
                description="Testing all API connections and keys...",
                color=discord.Color.blue()
            )
            
            results = []
            
            # 1. Test Database
            try:
                db_session = SessionLocal()
                try:
                    result = db_session.execute(text("SELECT COUNT(*) FROM accounts"))
                    count = result.scalar()
                    results.append(("✅", "Database", f"Connected ({count} accounts)"))
                finally:
                    db_session.close()
            except Exception as e:
                results.append(("❌", "Database", f"Error: {str(e)[:50]}"))
            
            # 2. Test Google Drive API
            try:
                test_result = self.drive_monitor.service.about().get(fields="user").execute()
                email = test_result.get('user', {}).get('emailAddress', 'Unknown')
                results.append(("✅", "Google Drive API", f"Connected as {email}"))
            except Exception as e:
                results.append(("❌", "Google Drive API", f"Error: {str(e)[:50]}"))
            
            # 3. Test OpenAI API
            try:
                import openai
                from openai import OpenAI
                client = OpenAI(api_key=os.getenv('OPENAI_API_KEY'))
                # List models to test connection
                models = client.models.list()
                results.append(("✅", "OpenAI API", "Connected (Key valid)"))
            except Exception as e:
                results.append(("❌", "OpenAI API", f"Error: {str(e)[:50]}"))
            
            # 4. Test Upload-Post API
            try:
                api_key = os.getenv('UPLOAD_POST_API_KEY')
                if not api_key:
                    results.append(("❌", "Upload-Post API", "API key not found"))
                else:
                    # Test by checking API key format (starts with expected prefix)
                    response = requests.get(
                        'https://upload-post.com/api/v1/accounts',
                        headers={'Authorization': f'Bearer {api_key}'},
                        timeout=10
                    )
                    if response.status_code == 200:
                        accounts = response.json()
                        results.append(("✅", "Upload-Post API", f"Connected ({len(accounts)} accounts)"))
                    else:
                        results.append(("⚠️", "Upload-Post API", f"Status: {response.status_code}"))
            except Exception as e:
                results.append(("❌", "Upload-Post API", f"Error: {str(e)[:50]}"))
            
            # 5. Discord Bot (already proven by this command working)
            results.append(("✅", "Discord Bot", f"Connected as {self.user.name}"))
            
            # 6. Test Environment Variables
            required_secrets = ['DISCORD_BOT_TOKEN', 'GOOGLE_CREDENTIALS_JSON', 'OPENAI_API_KEY', 'UPLOAD_POST_API_KEY', 'DATABASE_URL']
            missing = [s for s in required_secrets if not os.getenv(s)]
            if missing:
                results.append(("❌", "Environment Secrets", f"Missing: {', '.join(missing)}"))
            else:
                results.append(("✅", "Environment Secrets", f"All {len(required_secrets)} secrets present"))
            
            # 7. Validate Upload-Post profiles for all accounts
            try:
                accounts = self.account_manager.get_all_accounts()
                profile_issues = []
                for account in accounts:
                    username = account.get('username')
                    validation = self.uploader.validate_uploadpost_profile(username)
                    if not validation['valid']:
                        profile_issues.append(f"{username}: {validation['error']}")
                
                if profile_issues:
                    issue_summary = "; ".join(profile_issues[:3])  # Show first 3
                    if len(profile_issues) > 3:
                        issue_summary += f" (+{len(profile_issues) - 3} more)"
                    results.append(("⚠️", "Upload-Post Profiles", issue_summary))
                else:
                    results.append(("✅", "Upload-Post Profiles", f"All {len(accounts)} account profiles validated"))
            except Exception as e:
                results.append(("❌", "Upload-Post Profiles", f"Error: {str(e)[:50]}"))
            
            # Build embed
            embed.description = "Diagnostic Results:"
            for emoji, service, status in results:
                embed.add_field(
                    name=f"{emoji} {service}",
                    value=status,
                    inline=False
                )
            
            # Overall status
            failed = [r for r in results if r[0] == "❌"]
            warnings = [r for r in results if r[0] == "⚠️"]
            
            if failed:
                embed.color = discord.Color.red()
                embed.set_footer(text=f"❌ {len(failed)} service(s) failed")
            elif warnings:
                embed.color = discord.Color.orange()
                embed.set_footer(text=f"⚠️ {len(warnings)} warning(s)")
            else:
                embed.color = discord.Color.green()
                embed.set_footer(text="✅ All systems operational")
            
            await interaction.followup.send(embed=embed)
            self.logger.info(f"Diagnostics run - {len(failed)} failed, {len(warnings)} warnings")
        
        @self.tree.command(name="errors", description="View current platform errors and retry status")
        async def errors(interaction: discord.Interaction):
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            # Get active failures from RetryManager
            failures = RetryManager.get_active_failures(limit=20)
            
            if not failures:
                embed = discord.Embed(
                    title="✅ No Platform Errors!",
                    description="All systems operational - no active upload failures",
                    color=discord.Color.green()
                )
                await interaction.followup.send(embed=embed)
                return
            
            # Group failures by account
            by_account = {}
            for failure in failures:
                username = failure['username']
                if username not in by_account:
                    by_account[username] = []
                by_account[username].append(failure)
            
            # Build embed with all failures
            embed = discord.Embed(
                title="⚠️ Active Platform Errors",
                description=f"Found {len(failures)} active failure(s) across {len(by_account)} account(s)",
                color=discord.Color.orange()
            )
            
            platform_emojis = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸', 'x': '𝕏', 'threads': '🧵'}
            platform_names = {'tiktok': 'TikTok', 'youtube': 'YouTube', 'instagram': 'Instagram', 'x': 'X', 'threads': 'Threads'}
            
            current_time = datetime.now(pytz.UTC)
            
            for username, account_failures in by_account.items():
                failure_lines = []
                
                for failure in account_failures:
                    platform = failure['platform']
                    filename = failure['filename']
                    error_reason = failure['error_reason']
                    attempt_number = failure['attempt_number']
                    next_retry_time = failure['next_retry_time']
                    
                    # Normalize error message
                    normalized = self.uploader._normalize_error(platform, error_reason)
                    user_friendly_error = normalized['user_message']
                    
                    emoji = platform_emojis.get(platform, '📱')
                    platform_name = platform_names.get(platform, platform.title())
                    
                    # Check if reached 5 attempts (will auto-reschedule)
                    if attempt_number >= 5:
                        icon = "🔄"
                        retry_info = "🔄 Will auto-reschedule for 24h later (infinite retries)"
                        failure_lines.append(
                            f"{icon} **{emoji} {platform_name}** - {filename[:30]}\n"
                            f"   └ {user_friendly_error}\n"
                            f"   └ {retry_info}"
                        )
                    else:
                        # Calculate time until next retry
                        time_until_retry = next_retry_time - current_time
                        
                        if time_until_retry.total_seconds() > 0:
                            # Format time remaining
                            hours = int(time_until_retry.total_seconds() // 3600)
                            minutes = int((time_until_retry.total_seconds() % 3600) // 60)
                            
                            if hours > 0:
                                retry_str = f"in {hours}h {minutes}m"
                            elif minutes > 0:
                                retry_str = f"in {minutes} min"
                            else:
                                retry_str = "soon"
                        else:
                            retry_str = "ready now"
                        
                        # Calculate attempts remaining
                        attempts_remaining = 5 - attempt_number
                        
                        # Choose icon based on attempt number
                        if attempt_number >= 4:
                            icon = "❌"  # Last attempt
                        else:
                            icon = "⏰"  # Retrying
                        
                        failure_lines.append(
                            f"{icon} **{emoji} {platform_name}** - {filename[:30]}\n"
                            f"   └ {user_friendly_error}\n"
                            f"   └ Retry {retry_str} • {attempts_remaining} attempts left"
                        )
                
                # Add field for this account (max 1024 chars per field)
                field_value = "\n\n".join(failure_lines[:3])  # Limit to 3 per account to avoid overflow
                if len(account_failures) > 3:
                    field_value += f"\n\n...and {len(account_failures) - 3} more"
                
                embed.add_field(
                    name=f"👤 {username}",
                    value=field_value,
                    inline=False
                )
            
            embed.set_footer(text="💡 Failures will retry automatically with exponential backoff")
            
            await interaction.followup.send(embed=embed)
        
        @self.tree.command(name="scheduled", description="View scheduled posts")
        @app_commands.describe(username="Account username (leave empty for all)")
        @app_commands.autocomplete(username=self.username_autocomplete)
        async def scheduled(interaction: discord.Interaction, username: Optional[str] = None):
            # Defer immediately
            await interaction.response.defer()
            
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.followup.send(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            if username:
                posts = self.scheduling_queue.get_user_scheduled_posts(username)
                if not posts:
                    await interaction.followup.send(f"📭 No scheduled posts for **{username}**", ephemeral=True)
                    return
                
                # Sort posts by scheduled time
                posts_sorted = sorted(posts, key=lambda p: p['scheduled_at'])
                
                embed = discord.Embed(
                    title=f"📅 Scheduled Posts: {username}",
                    description=f"{len(posts)} pending post(s)",
                    color=discord.Color.blue()
                )
                
                for i, post in enumerate(posts_sorted[:10], 1):
                    scheduled_time = datetime.fromisoformat(post['scheduled_at'])
                    bangkok_time = scheduled_time.astimezone(self.bangkok_tz)
                    ny_str = scheduled_time.strftime('%I:%M %p')
                    bangkok_str = bangkok_time.strftime('%I:%M %p')
                    ny_date = scheduled_time.strftime('%b %d')
                    bangkok_date = bangkok_time.strftime('%b %d')
                    
                    # Get platforms with emojis
                    platform_emojis = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸', 'x': '𝕏', 'threads': '🧵'}
                    platform_names = {'tiktok': 'TikTok', 'youtube': 'YouTube', 'instagram': 'Instagram', 'x': 'X', 'threads': 'Threads'}
                    platforms = post.get('platforms', [])
                    
                    # Get platform-specific retry times
                    scheduled_post_id = post.get('id')
                    platform_times = {}
                    if scheduled_post_id and platforms:
                        platform_times = self.get_platform_specific_times(scheduled_post_id, platforms)
                    
                    # Build platform display with individual times
                    platform_time_parts = []
                    has_different_times = False
                    
                    if platforms and platform_times:
                        for p in platforms:
                            emoji = platform_emojis.get(p, '📱')
                            name = platform_names.get(p, p.title())
                            
                            # Use platform-specific retry time if available, otherwise use main scheduled time
                            platform_time = platform_times.get(p)
                            if platform_time:
                                has_different_times = True
                                platform_ny = platform_time.astimezone(self.ny_tz)
                                platform_bangkok = platform_time.astimezone(self.bangkok_tz)
                                ny_time_str = platform_ny.strftime('%I:%M %p')
                                bangkok_time_str = platform_bangkok.strftime('%I:%M %p')
                                platform_time_parts.append(f"{emoji} {name} (🇺🇸 {ny_time_str} • 🇹🇭 {bangkok_time_str})")
                            else:
                                platform_ny = scheduled_time.astimezone(self.ny_tz)
                                platform_bangkok = scheduled_time.astimezone(self.bangkok_tz)
                                ny_time_str = platform_ny.strftime('%I:%M %p')
                                bangkok_time_str = platform_bangkok.strftime('%I:%M %p')
                                platform_time_parts.append(f"{emoji} {name} (🇺🇸 {ny_time_str} • 🇹🇭 {bangkok_time_str})")
                    else:
                        # Fallback if no platforms specified
                        platform_time_parts = ["📱 All Platforms"]
                    
                    platform_str = ' • '.join(platform_time_parts)
                    
                    # Build value with main time and platform-specific times
                    if has_different_times:
                        value = (
                            f"**Main Schedule:** 🇺🇸 {ny_str} ({ny_date}) • 🇹🇭 {bangkok_str} ({bangkok_date})\n"
                            f"**Platform Times:** {platform_str}"
                        )
                    else:
                        value = f"{platform_str}\n🇺🇸 {ny_str} ({ny_date}) • 🇹🇭 {bangkok_str} ({bangkok_date})"
                    
                    embed.add_field(
                        name=f"#{i} {post['filename'][:40]}",
                        value=value,
                        inline=False
                    )
                
                if len(posts) > 10:
                    embed.add_field(name="...", value=f"And {len(posts) - 10} more", inline=False)
                
                # Always add buttons to view full schedule and copy
                view = ScheduleView(posts_sorted, username, self.ny_tz, self.bangkok_tz, self)
                await interaction.followup.send(embed=embed, view=view)
            else:
                all_posts = self.scheduling_queue.get_pending_posts()
                if not all_posts:
                    await interaction.followup.send("📭 No scheduled posts", ephemeral=True)
                    return
                
                by_user = {}
                for post in all_posts:
                    user = post['username']
                    if user not in by_user:
                        by_user[user] = []
                    by_user[user].append(post)
                
                embed = discord.Embed(
                    title="📅 All Scheduled Posts",
                    description=f"{len(all_posts)} total pending post(s) across {len(by_user)} account(s)",
                    color=discord.Color.blue()
                )
                
                # Limit to prevent Discord 2000 char limit - show max 6 accounts with 3 posts each
                MAX_ACCOUNTS = 6
                MAX_POSTS_PER_ACCOUNT = 3
                
                accounts_shown = 0
                for user, posts in sorted(by_user.items(), key=lambda x: len(x[1]), reverse=True):
                    if accounts_shown >= MAX_ACCOUNTS:
                        break
                    
                    posts_sorted = sorted(posts, key=lambda p: p['scheduled_at'])
                    posts_text = ""
                    for post in posts_sorted[:MAX_POSTS_PER_ACCOUNT]:
                        scheduled_time = datetime.fromisoformat(post['scheduled_at'])
                        bangkok_time = scheduled_time.astimezone(self.bangkok_tz)
                        time_str = bangkok_time.strftime('%I:%M %p')
                        date_str = bangkok_time.strftime('%b %d')
                        posts_text += f"• {time_str} ({date_str})\n"
                    
                    if len(posts) > MAX_POSTS_PER_ACCOUNT:
                        posts_text += f"_...and {len(posts) - MAX_POSTS_PER_ACCOUNT} more_"
                    
                    embed.add_field(
                        name=f"{user} - {len(posts)} post(s)", 
                        value=posts_text, 
                        inline=True
                    )
                    accounts_shown += 1
                
                # Add footer if we didn't show all accounts
                if len(by_user) > MAX_ACCOUNTS:
                    embed.set_footer(text=f"Showing {MAX_ACCOUNTS} of {len(by_user)} accounts. Use /scheduled <username> to see specific account.")
                
                await interaction.followup.send(embed=embed)
        
        @self.tree.command(name="status", description="View system status")
        async def status(interaction: discord.Interaction):
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            accounts = self.account_manager.list_accounts()
            all_pending = self.scheduling_queue.get_pending_posts()
            
            embed = discord.Embed(
                title="🤖 Auto-Repost Bot Status",
                color=discord.Color.blue()
            )
            
            embed.add_field(name="Accounts", value=str(len(accounts)), inline=True)
            embed.add_field(name="Total Scheduled", value=str(len(all_pending)), inline=True)
            embed.add_field(name="Scheduler", value="🟢 Active", inline=True)
            
            if accounts:
                # Split accounts into multiple fields for better readability (max 3 accounts per field)
                accounts_per_field = 3
                
                for i in range(0, len(accounts), accounts_per_field):
                    account_batch = accounts[i:i+accounts_per_field]
                    kpi_lines = []
                    
                    for acc in account_batch:
                        account_config = self.account_manager.get_account(acc)
                        if not account_config:
                            continue
                        
                        status = self.account_manager.get_kpi_status(acc)
                        scheduled_today = self.scheduling_queue.count_scheduled_posts_today(acc)
                        
                        # Show enhanced per-platform summary
                        platform_summary = []
                        
                        if status:
                            for p, pstatus in status['platforms'].items():
                                emoji = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸', 'x': '𝕏', 'threads': '🧵'}.get(p, '📱')
                                posted = pstatus['posts']
                                
                                if pstatus['limit'] == 'Unlimited':
                                    platform_summary.append(f"{emoji}{posted}")
                                else:
                                    limit = pstatus['limit']
                                    remaining = max(limit - posted, 0)
                                    platform_summary.append(f"{emoji}{posted}/{limit}({remaining} left)")
                        else:
                            # New account with no posts yet - show all zeros
                            for p in account_config.get('platforms', []):
                                emoji = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸', 'x': '𝕏', 'threads': '🧵'}.get(p, '📱')
                                limit = account_config.get('kpi_limit', 10)
                                platform_summary.append(f"{emoji}0/{limit}({limit} left)")
                        
                        # Format: Account name on one line, platforms on next line with indent
                        account_line = f"**{acc}**\n    {' | '.join(platform_summary)}"
                        if scheduled_today > 0:
                            account_line += f"\n    📅 {scheduled_today} scheduled today"
                        kpi_lines.append(account_line)
                    
                    kpi_status = "\n\n".join(kpi_lines)
                    if kpi_status:
                        field_num = (i // accounts_per_field) + 1
                        field_name = f"📊 Accounts {i+1}-{min(i+accounts_per_field, len(accounts))}" if len(accounts) > accounts_per_field else "📊 24-Hour KPIs"
                        embed.add_field(name=field_name, value=kpi_status, inline=False)
            
            await interaction.followup.send(embed=embed)
        
        @self.tree.command(name="debug_duplicates", description="[DEBUG] Check for duplicate file IDs in schedule")
        async def debug_duplicates(interaction: discord.Interaction):
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            try:
                all_posts = self.scheduling_queue.queue
                processed = self.drive_monitor._get_processed_files()
                
                # Find duplicates in schedule
                file_ids = [p['drive_file_id'] for p in all_posts if p['status'] in ['pending', 'posted']]
                duplicates_in_schedule = {}
                for file_id in file_ids:
                    count = file_ids.count(file_id)
                    if count > 1:
                        duplicates_in_schedule[file_id] = count
                
                # Find pending posts of already processed files
                pending_but_processed = []
                for post in all_posts:
                    if post['status'] == 'pending' and post['drive_file_id'] in processed:
                        pending_but_processed.append(post)
                
                embed = discord.Embed(
                    title="🔍 Duplicate Check Results",
                    color=discord.Color.red() if (duplicates_in_schedule or pending_but_processed) else discord.Color.green()
                )
                
                embed.add_field(name="Total Posts in Queue", value=str(len(all_posts)), inline=True)
                embed.add_field(name="Processed Files Tracked", value=str(len(processed)), inline=True)
                embed.add_field(name="Unique File IDs", value=str(len(set(file_ids))), inline=True)
                
                if duplicates_in_schedule:
                    dup_text = ""
                    for file_id, count in list(duplicates_in_schedule.items())[:5]:
                        dup_text += f"• `{file_id[:20]}...` appears {count} times\n"
                    if len(duplicates_in_schedule) > 5:
                        dup_text += f"_...and {len(duplicates_in_schedule) - 5} more_"
                    embed.add_field(name="⚠️ Duplicates in Schedule", value=dup_text, inline=False)
                else:
                    embed.add_field(name="✅ Duplicates in Schedule", value="None found", inline=False)
                
                if pending_but_processed:
                    pbp_text = ""
                    for post in pending_but_processed[:5]:
                        scheduled_time = datetime.fromisoformat(post['scheduled_at'])
                        time_str = scheduled_time.strftime('%b %d %I:%M %p')
                        pbp_text += f"• {post['username']}: {time_str}\n"
                    if len(pending_but_processed) > 5:
                        pbp_text += f"_...and {len(pending_but_processed) - 5} more_"
                    embed.add_field(name="⚠️ Pending But Already Processed", value=pbp_text, inline=False)
                else:
                    embed.add_field(name="✅ Pending But Already Processed", value="None found", inline=False)
                
                await interaction.followup.send(embed=embed)
                
            except Exception as e:
                await interaction.followup.send(f"❌ Error: {str(e)}")
        
        @self.tree.command(name="debug_logs", description="[DEBUG] Show recent system logs")
        async def debug_logs(interaction: discord.Interaction):
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            try:
                log_file = "logs/bot.log"
                if os.path.exists(log_file):
                    with open(log_file, 'r') as f:
                        lines = f.readlines()
                        recent_lines = lines[-30:]  # Last 30 lines
                    
                    log_text = "```\n" + "".join(recent_lines[-1500:]) + "\n```"  # Max 1500 chars
                    
                    embed = discord.Embed(
                        title="📋 Recent System Logs",
                        description=log_text[:4000],  # Discord limit
                        color=discord.Color.blue()
                    )
                    embed.set_footer(text="Showing last 30 log entries")
                else:
                    embed = discord.Embed(
                        title="📋 Recent System Logs",
                        description="No log file found",
                        color=discord.Color.light_gray()
                    )
                
                await interaction.followup.send(embed=embed)
                
            except Exception as e:
                await interaction.followup.send(f"❌ Error: {str(e)}")
        
        @self.tree.command(name="delete_post", description="Delete scheduled posts by platform")
        @app_commands.describe(
            username="Account username",
            platform="Platform to filter by",
            filenames="Select filename(s) or type comma-separated (e.g., video1.mp4, video2.mp4)"
        )
        @app_commands.autocomplete(
            username=self.username_autocomplete, 
            platform=self.platform_autocomplete,
            filenames=self.filename_autocomplete
        )
        async def delete_post(interaction: discord.Interaction, username: str, platform: str, filenames: str):
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            # Get all posts for this user
            all_posts = self.scheduling_queue.get_user_scheduled_posts(username)
            
            if not all_posts:
                await interaction.followup.send(f"📭 No scheduled posts found for **{username}**", ephemeral=True)
                return
            
            # Filter by platform
            platform_map = {
                'all': None,
                'tiktok': 'tiktok',
                'youtube': 'youtube',
                'instagram': 'instagram',
                'x': 'x',
                'threads': 'threads'
            }
            
            selected_platform = platform_map.get(platform.lower())
            
            if selected_platform:
                # Filter posts that include this platform
                filtered_posts = [p for p in all_posts if selected_platform in p.get('platforms', [])]
            else:
                # "all" - show all posts
                filtered_posts = all_posts
            
            if not filtered_posts:
                await interaction.followup.send(
                    f"📭 No posts found for **{username}** on **{platform}**",
                    ephemeral=True
                )
                return
            
            # Parse comma-separated filenames
            filename_list = [f.strip() for f in filenames.split(',')]
            
            # Find and delete matching posts
            deleted_posts = []
            not_found = []
            
            for filename in filename_list:
                found = False
                for post in filtered_posts:
                    if post['filename'].lower() == filename.lower():
                        success = self.scheduling_queue.delete_post(post['id'])
                        if success:
                            deleted_posts.append(post)
                            found = True
                            break
                
                if not found:
                    not_found.append(filename)
            
            # Build response
            if deleted_posts:
                embed = discord.Embed(
                    title=f"🗑️ Deleted {len(deleted_posts)} Post(s)",
                    description=f"Successfully removed from **{username}**",
                    color=discord.Color.red()
                )
                
                deleted_list = "\n".join([f"• {p['filename']}" for p in deleted_posts[:10]])
                if len(deleted_posts) > 10:
                    deleted_list += f"\n_...and {len(deleted_posts) - 10} more_"
                
                embed.add_field(name="Deleted", value=deleted_list, inline=False)
                
                if not_found:
                    not_found_list = ", ".join(not_found[:5])
                    if len(not_found) > 5:
                        not_found_list += f" (+{len(not_found) - 5} more)"
                    embed.add_field(name="⚠️ Not Found", value=not_found_list, inline=False)
                
                await interaction.followup.send(embed=embed)
            else:
                await interaction.followup.send(
                    f"❌ No matching posts found to delete.\n\nUse `/scheduled {username}` to see available posts.",
                    ephemeral=True
                )
        
        @self.tree.command(name="clear_account", description="[ADMIN] Clear pending posts for an account")
        @app_commands.describe(username="Account to clear pending posts")
        @app_commands.autocomplete(username=self.username_autocomplete)
        async def clear_account(interaction: discord.Interaction, username: str):
            # CRITICAL: Defer IMMEDIATELY to prevent timeout
            await interaction.response.defer()
            
            # Channel check after defer
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.followup.send(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            loop = asyncio.get_event_loop()
            count = await loop.run_in_executor(
                self.executor,
                self.scheduling_queue.clear_queue,
                username
            )
            
            embed = discord.Embed(
                title="🗑️ Pending Posts Cleared",
                description=f"Removed **{count}** pending posts for **{username}**",
                color=discord.Color.orange()
            )
            embed.add_field(name="Note", value="Only pending posts were cleared. Use `/reset_account` to clear everything including history.", inline=False)
            
            await interaction.followup.send(embed=embed)
        
        @self.tree.command(name="reset_account", description="[ADMIN] COMPLETELY reset an account (clears ALL data + history)")
        @app_commands.describe(username="Account to completely reset")
        @app_commands.autocomplete(username=self.username_autocomplete)
        async def reset_account(interaction: discord.Interaction, username: str):
            # CRITICAL: Defer IMMEDIATELY to prevent timeout
            await interaction.response.defer()
            
            # Channel check after defer
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.followup.send(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(
                self.executor,
                self.scheduling_queue.reset_account_completely,
                username
            )
            
            if 'error' in result:
                await interaction.followup.send(f"❌ Error: {result['error']}", ephemeral=True)
                return
            
            embed = discord.Embed(
                title="🧹 Account Completely Reset",
                description=f"**{username}** has been wiped clean!",
                color=discord.Color.red()
            )
            embed.add_field(name="Scheduled Posts Deleted", value=str(result['scheduled_posts']), inline=True)
            embed.add_field(name="History Records Deleted", value=str(result['history_records']), inline=True)
            embed.add_field(name="✅ Result", value="All videos can now be scheduled fresh from Google Drive", inline=False)
            
            await interaction.followup.send(embed=embed)
        
        @self.tree.command(name="sync_platforms", description="Auto-detect and sync connected platforms from Upload-Post")
        @app_commands.describe(username="Account to sync (leave empty for all accounts)")
        @app_commands.autocomplete(username=self.username_autocomplete)
        async def sync_platforms(interaction: discord.Interaction, username: Optional[str] = None):
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            loop = asyncio.get_event_loop()
            
            if username:
                # Sync single account
                connected = await loop.run_in_executor(
                    self.executor,
                    self.uploader.get_connected_platforms,
                    username
                )
                
                if connected:
                    self.account_manager.update_account(username, {'platforms': connected})
                    
                    platform_emojis = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸', 'x': '𝕏', 'threads': '🧵'}
                    platform_list = ' '.join([platform_emojis.get(p, '📱') for p in connected])
                    
                    embed = discord.Embed(
                        title=f"✅ Synced Platforms for {username}",
                        description=f"Auto-detected from Upload-Post API",
                        color=discord.Color.green()
                    )
                    embed.add_field(name="Connected Platforms", value=f"{platform_list}\n{', '.join(connected)}", inline=False)
                    await interaction.followup.send(embed=embed)
                else:
                    await interaction.followup.send(f"❌ Could not detect platforms for **{username}**. Check Upload-Post connection.")
            else:
                # Sync all accounts
                accounts = self.account_manager.list_accounts()
                results = []
                
                for acc in accounts:
                    connected = await loop.run_in_executor(
                        self.executor,
                        self.uploader.get_connected_platforms,
                        acc
                    )
                    
                    if connected:
                        self.account_manager.update_account(acc, {'platforms': connected})
                        results.append(f"**{acc}**: {', '.join(connected)}")
                    else:
                        results.append(f"**{acc}**: ❌ No platforms detected")
                
                embed = discord.Embed(
                    title="✅ Platform Sync Complete",
                    description="Auto-detected all platforms from Upload-Post API",
                    color=discord.Color.green()
                )
                embed.add_field(name="Synced Accounts", value='\n'.join(results), inline=False)
                embed.add_field(name="Note", value="All accounts now use their actually connected platforms", inline=False)
                
                await interaction.followup.send(embed=embed)
        
        @self.tree.command(name="set_cta", description="Set custom CTA message for AI-generated captions")
        @app_commands.describe(
            username="Account username",
            cta_message="CTA message to append to captions (e.g., 'Comment AI for the link!')"
        )
        @app_commands.autocomplete(username=self.username_autocomplete)
        async def set_cta(interaction: discord.Interaction, username: str, cta_message: str):
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            try:
                db = SessionLocal()
                try:
                    account = db.query(Account).filter(Account.username == username).first()
                    if not account:
                        await interaction.followup.send(f"❌ Account **{username}** not found!")
                        return
                    
                    account.caption_cta = cta_message
                    db.commit()
                    
                    embed = discord.Embed(
                        title="✅ CTA Set Successfully",
                        description=f"Updated CTA for **{username}**",
                        color=discord.Color.green()
                    )
                    embed.add_field(name="Account", value=username, inline=False)
                    embed.add_field(name="CTA Message", value=cta_message, inline=False)
                    embed.add_field(
                        name="Preview",
                        value=f"```\nYour AI caption will appear here...\n\n{cta_message}\n```",
                        inline=False
                    )
                    embed.add_field(
                        name="Note",
                        value="This CTA will be appended to all future AI-generated captions for this account",
                        inline=False
                    )
                    
                    await interaction.followup.send(embed=embed)
                    self.logger.info(f"CTA set for {username}: {cta_message}")
                    
                finally:
                    db.close()
            except Exception as e:
                self.logger.error(f"Error setting CTA: {e}")
                await interaction.followup.send(f"❌ Error setting CTA: {str(e)}")
        
        @self.tree.command(name="view_cta", description="View current CTA message for an account")
        @app_commands.describe(username="Account username")
        @app_commands.autocomplete(username=self.username_autocomplete)
        async def view_cta(interaction: discord.Interaction, username: str):
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            try:
                db = SessionLocal()
                try:
                    account = db.query(Account).filter(Account.username == username).first()
                    if not account:
                        await interaction.followup.send(f"❌ Account **{username}** not found!")
                        return
                    
                    if account.caption_cta:
                        embed = discord.Embed(
                            title=f"📋 CTA for {username}",
                            description="Current call-to-action message",
                            color=discord.Color.blue()
                        )
                        embed.add_field(name="Account", value=username, inline=False)
                        embed.add_field(name="CTA Message", value=account.caption_cta, inline=False)
                        embed.add_field(
                            name="Preview",
                            value=f"```\nYour AI caption will appear here...\n\n{account.caption_cta}\n```",
                            inline=False
                        )
                    else:
                        embed = discord.Embed(
                            title=f"📋 CTA for {username}",
                            description="No CTA configured",
                            color=discord.Color.orange()
                        )
                        embed.add_field(name="Account", value=username, inline=False)
                        embed.add_field(name="Status", value="❌ No CTA set", inline=False)
                        embed.add_field(
                            name="Set CTA",
                            value=f"Use `/set_cta username:{username} cta_message:Your message here`",
                            inline=False
                        )
                    
                    await interaction.followup.send(embed=embed)
                    
                finally:
                    db.close()
            except Exception as e:
                self.logger.error(f"Error viewing CTA: {e}")
                await interaction.followup.send(f"❌ Error viewing CTA: {str(e)}")
        
        @self.tree.command(name="remove_cta", description="Remove CTA message for an account")
        @app_commands.describe(username="Account username")
        @app_commands.autocomplete(username=self.username_autocomplete)
        async def remove_cta(interaction: discord.Interaction, username: str):
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            try:
                db = SessionLocal()
                try:
                    account = db.query(Account).filter(Account.username == username).first()
                    if not account:
                        await interaction.followup.send(f"❌ Account **{username}** not found!")
                        return
                    
                    if not account.caption_cta:
                        await interaction.followup.send(f"ℹ️ **{username}** has no CTA configured")
                        return
                    
                    current_cta = account.caption_cta
                    
                    embed = discord.Embed(
                        title="⚠️ Confirm CTA Removal",
                        description=f"Are you sure you want to remove the CTA for **{username}**?",
                        color=discord.Color.orange()
                    )
                    embed.add_field(name="Account", value=username, inline=False)
                    embed.add_field(name="Current CTA", value=current_cta, inline=False)
                    embed.add_field(
                        name="Warning",
                        value="This will remove the CTA from all future captions",
                        inline=False
                    )
                    
                    view = ConfirmRemoveCTAView(username, self)
                    await interaction.followup.send(embed=embed, view=view)
                    
                finally:
                    db.close()
            except Exception as e:
                self.logger.error(f"Error removing CTA: {e}")
                await interaction.followup.send(f"❌ Error removing CTA: {str(e)}")
        
        @self.tree.command(name="set_platform_limit", description="Set daily post limit for a specific platform")
        @app_commands.describe(
            username="Account username",
            platform="Platform name (tiktok, instagram, youtube, x, threads)",
            limit="Daily post limit (number of posts per 24 hours)"
        )
        @app_commands.autocomplete(username=self.username_autocomplete)
        @app_commands.choices(platform=[
            app_commands.Choice(name="TikTok", value="tiktok"),
            app_commands.Choice(name="Instagram", value="instagram"),
            app_commands.Choice(name="YouTube", value="youtube"),
            app_commands.Choice(name="X (Twitter)", value="x"),
            app_commands.Choice(name="Threads", value="threads")
        ])
        async def set_platform_limit(interaction: discord.Interaction, username: str, platform: str, limit: int):
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            if limit < 1:
                await interaction.followup.send("❌ Limit must be at least 1 post per day!")
                return
            
            try:
                db = SessionLocal()
                try:
                    account = db.query(Account).filter(Account.username == username).first()
                    if not account:
                        await interaction.followup.send(f"❌ Account **{username}** not found!")
                        return
                    
                    # Initialize platform_limits if None
                    if account.platform_limits is None:
                        account.platform_limits = {}
                    
                    # Update the specific platform limit (create new dict for JSONB change tracking)
                    updated_limits = dict(account.platform_limits)
                    updated_limits[platform] = limit
                    account.platform_limits = updated_limits
                    flag_modified(account, 'platform_limits')
                    db.commit()
                    
                    # Get all current limits for display
                    all_limits = account.platform_limits.copy()
                    
                    embed = discord.Embed(
                        title="✅ Platform Limit Set Successfully",
                        description=f"Updated {platform.upper()} limit for **{username}**",
                        color=discord.Color.green()
                    )
                    embed.add_field(name="Account", value=username, inline=False)
                    embed.add_field(name="Platform", value=platform.upper(), inline=True)
                    embed.add_field(name="Daily Limit", value=f"{limit} posts/24h", inline=True)
                    
                    # Show all platform limits
                    limits_text = "\n".join([
                        f"**{p.upper()}**: {l} posts/24h" 
                        for p, l in sorted(all_limits.items())
                    ]) or "No platform-specific limits set"
                    embed.add_field(name="All Platform Limits", value=limits_text, inline=False)
                    embed.add_field(
                        name="Fallback",
                        value=f"Platforms without specific limits use account limit: **{account.kpi_limit} posts/24h**",
                        inline=False
                    )
                    
                    await interaction.followup.send(embed=embed)
                    
                finally:
                    db.close()
            except Exception as e:
                self.logger.error(f"Error setting platform limit: {e}")
                await interaction.followup.send(f"❌ Error setting platform limit: {str(e)}")
        
        @self.tree.command(name="view_platform_limits", description="View daily post limits for all platforms")
        @app_commands.describe(username="Account username")
        @app_commands.autocomplete(username=self.username_autocomplete)
        async def view_platform_limits(interaction: discord.Interaction, username: str):
            if self.allowed_channel_id and interaction.channel_id != self.allowed_channel_id:
                await interaction.response.send_message(f"⚠️ Please use commands in <#{self.allowed_channel_id}>", ephemeral=True)
                return
            
            await interaction.response.defer()
            
            try:
                db = SessionLocal()
                try:
                    account = db.query(Account).filter(Account.username == username).first()
                    if not account:
                        await interaction.followup.send(f"❌ Account **{username}** not found!")
                        return
                    
                    embed = discord.Embed(
                        title=f"📊 Platform Limits for {username}",
                        description="Daily post limits per platform (24-hour rolling window)",
                        color=discord.Color.blue()
                    )
                    
                    embed.add_field(name="Account", value=username, inline=False)
                    embed.add_field(name="Default Account Limit", value=f"{account.kpi_limit} posts/24h", inline=False)
                    
                    # Show platform-specific limits
                    if account.platform_limits:
                        limits_text = "\n".join([
                            f"**{p.upper()}**: {l} posts/24h" 
                            for p, l in sorted(account.platform_limits.items())
                        ])
                        embed.add_field(name="Platform-Specific Limits", value=limits_text, inline=False)
                    else:
                        embed.add_field(
                            name="Platform-Specific Limits", 
                            value="❌ No platform-specific limits configured",
                            inline=False
                        )
                    
                    # Show connected platforms
                    if account.platforms:
                        platforms_text = ", ".join([p.upper() for p in account.platforms])
                        embed.add_field(name="Connected Platforms", value=platforms_text, inline=False)
                    
                    embed.add_field(
                        name="How It Works",
                        value="Platforms with specific limits use those values. Others fall back to the account limit.",
                        inline=False
                    )
                    
                    await interaction.followup.send(embed=embed)
                    
                finally:
                    db.close()
            except Exception as e:
                self.logger.error(f"Error viewing platform limits: {e}")
                await interaction.followup.send(f"❌ Error viewing platform limits: {str(e)}")
        
        await self.tree.sync()
        self.logger.info("Slash commands synced with Discord")
    
    @tasks.loop(minutes=1)
    async def scheduler_loop(self):
        """Background task to process scheduled posts"""
        try:
            self.logger.info("🔍 Scheduler loop running...")
            
            # CRITICAL FIX: Temporarily disable retry processing to unblock due posts
            # Retries were blocking the scheduler from ever processing new uploads
            # TODO: Move retry processing to separate task or limit execution time
            retry_manager = RetryManager()
            retry_entries = []  # DISABLED: retry_manager.get_posts_needing_retry(limit=5)
            
            if retry_entries:
                self.logger.info(f"🔄 Found {len(retry_entries)} platform retry entry(ies)")
            
            for retry_entry in retry_entries:
                try:
                    username = retry_entry['username']
                    file_id = retry_entry['drive_file_id']
                    filename = retry_entry['filename']
                    platform = retry_entry['platform']
                    account_id = retry_entry['account_id']
                    scheduled_post_id = retry_entry.get('scheduled_post_id')
                    attempt_number = retry_entry.get('attempt_number', 1)
                    
                    # SMART PLATFORM CHECK: Verify platform is connected before retrying
                    loop = asyncio.get_event_loop()
                    connected_platforms = await loop.run_in_executor(
                        self.executor,
                        self.uploader.get_connected_platforms,
                        username
                    )
                    
                    # Only proceed if platform is in connected list
                    # If API fails (returns []) or platform not connected, skip retry
                    if connected_platforms is not None and platform not in connected_platforms:
                        self.logger.warning(
                            f"⚠️ Skipping retry for {platform} on {username} - NOT connected in Upload-Post! "
                            f"Connected platforms: {connected_platforms}"
                        )
                        
                        # Mark this retry as permanently failed (give up)
                        db = SessionLocal()
                        try:
                            # Find the latest attempt for this platform
                            latest_attempt = db.query(PlatformUploadAttempt).filter(
                                and_(
                                    PlatformUploadAttempt.account_id == account_id,
                                    PlatformUploadAttempt.drive_file_id == file_id,
                                    PlatformUploadAttempt.platform == platform
                                )
                            ).order_by(PlatformUploadAttempt.timestamp.desc()).first()
                            
                            if latest_attempt and latest_attempt.attempt_number < 5:
                                # Set to max attempts to prevent future retries
                                latest_attempt.attempt_number = 5
                                latest_attempt.error_message = f"Platform not connected in Upload-Post (auto-detected)"
                                db.commit()
                                self.logger.info(f"✅ Marked {platform} as permanently failed for {username} (not connected)")
                        except Exception as e:
                            self.logger.error(f"Error marking retry as failed: {e}")
                            db.rollback()
                        finally:
                            db.close()
                        
                        if self.notification_channel:
                            platform_emojis = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸', 'x': '𝕏', 'threads': '🧵'}
                            platform_emoji = platform_emojis.get(platform, '📱')
                            await self.notification_channel.send(
                                f"⚠️ **Skipping Retry**\n"
                                f"📹 Filename: {filename}\n"
                                f"👤 Account: {username}\n"
                                f"🎯 Platform: {platform_emoji} {platform.title()}\n"
                                f"❌ **Not connected in Upload-Post**\n"
                                f"💡 Connect at Upload-Post.com or it will keep failing"
                            )
                        continue
                    
                    self.logger.info(f"🔄 Retrying platform {platform} for {filename} (attempt {attempt_number + 1}/5)")
                    
                    if self.notification_channel:
                        platform_emojis = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸', 'x': '𝕏', 'threads': '🧵'}
                        platform_emoji = platform_emojis.get(platform, '📱')
                        
                        await self.notification_channel.send(
                            f"🔄 **Retrying Platform**\n"
                            f"📹 Filename: {filename}\n"
                            f"👤 Account: {username}\n"
                            f"🎯 Platform: {platform_emoji} {platform.title()}\n"
                            f"📊 Attempt {attempt_number + 1}/5"
                        )
                    
                    account = self.account_manager.get_account(username)
                    if not account:
                        self.logger.error(f"Account {username} not found for retry")
                        continue
                    
                    downloads_dir = self.config['storage']['downloads_dir']
                    video_path = os.path.join(downloads_dir, filename)
                    
                    loop = asyncio.get_event_loop()
                    
                    success = await loop.run_in_executor(
                        self.executor, 
                        self.drive_monitor.download_video, 
                        file_id, 
                        video_path
                    )
                    
                    if not success:
                        self.logger.error(f"❌ Retry download failed for {filename}")
                        if self.notification_channel:
                            await self.notification_channel.send(
                                f"❌ **Retry download failed for {username}**: {filename}"
                            )
                        continue
                    
                    db_cta = SessionLocal()
                    caption_cta = None
                    try:
                        account_obj = db_cta.query(Account).filter(Account.username == username).first()
                        if account_obj:
                            caption_cta = account_obj.caption_cta
                    finally:
                        db_cta.close()
                    
                    captions = await loop.run_in_executor(
                        self.executor,
                        self.caption_generator.generate_all_platform_captions,
                        video_path,
                        username,
                        caption_cta
                    )
                    
                    single_platform = [platform]
                    result = await loop.run_in_executor(
                        self.executor,
                        self.uploader.upload_video,
                        video_path,
                        captions,
                        username,
                        single_platform,
                        file_id,
                        scheduled_post_id
                    )
                    
                    successful_platforms = result.get('successful_platforms', [])
                    failed_platforms = result.get('failed_platforms', [])
                    platform_results = result.get('platform_results', {})
                    
                    if platform in successful_platforms:
                        self.logger.info(f"✅ Retry successful for {filename} on {platform}")
                        
                        if scheduled_post_id:
                            db = SessionLocal()
                            try:
                                scheduled_post = db.query(ScheduledPost).filter(ScheduledPost.id == scheduled_post_id).first()
                                if scheduled_post:
                                    expected_platforms = scheduled_post.platforms or []
                                    
                                    all_successful = retry_manager.check_all_platforms_successful(
                                        account_id, file_id, expected_platforms
                                    )
                                    
                                    if all_successful:
                                        self.scheduling_queue.mark_as_posted(scheduled_post_id)
                                        self.account_manager.record_post(username, [platform])
                                        self.logger.info(f"✅ All platforms now successful for {filename}, marked as posted")
                                        
                                        # Move to "Posted" folder since all platforms succeeded
                                        file_info = await loop.run_in_executor(
                                            self.executor,
                                            self.drive_monitor.get_file_info,
                                            file_id
                                        )
                                        if file_info:
                                            parent_folder_id = file_info.get('parents', [None])[0]
                                            if parent_folder_id:
                                                posted_folder_id = await loop.run_in_executor(
                                                    self.executor,
                                                    self.drive_monitor.get_or_create_posted_folder,
                                                    parent_folder_id
                                                )
                                                move_success = await loop.run_in_executor(
                                                    self.executor,
                                                    self.drive_monitor.move_file_to_folder,
                                                    file_id,
                                                    posted_folder_id
                                                )
                                                if move_success:
                                                    self.logger.info(f"📁 Moved {filename} to Posted folder")
                                                else:
                                                    self.logger.error(f"❌ Failed to move {filename} to Posted folder - file will stay in current location")
                                        
                                        if self.notification_channel:
                                            platform_result = platform_results.get(platform, {})
                                            url = platform_result.get('url', '')
                                            url_str = f" - {url}" if url else ""
                                            
                                            await self.notification_channel.send(
                                                f"✅ **All Platforms Complete!**\n"
                                                f"📹 Filename: {filename}\n"
                                                f"👤 Account: {username}\n"
                                                f"🎉 Final platform {platform.title()} succeeded{url_str}\n\n"
                                                f"✅ Post marked as complete - all platforms successful!"
                                            )
                                    else:
                                        remaining_failed = retry_manager.get_failed_platforms_for_post(account_id, file_id)
                                        self.scheduling_queue.mark_post_partial(
                                            scheduled_post_id, 
                                            successful_platforms, 
                                            [{'platform': p} for p in remaining_failed]
                                        )
                                        self.account_manager.record_post(username, [platform])
                                        self.logger.info(
                                            f"✅ Platform {platform} succeeded for {filename}, "
                                            f"but still waiting for: {remaining_failed}"
                                        )
                                        
                                        if self.notification_channel:
                                            platform_result = platform_results.get(platform, {})
                                            url = platform_result.get('url', '')
                                            url_str = f" - {url}" if url else ""
                                            
                                            await self.notification_channel.send(
                                                f"✅ **Platform Retry Successful**\n"
                                                f"📹 Filename: {filename}\n"
                                                f"👤 Account: {username}\n"
                                                f"✅ {platform.title()} succeeded{url_str}\n\n"
                                                f"⏳ Still waiting for: {', '.join(remaining_failed)}"
                                            )
                            finally:
                                db.close()
                    
                    elif platform in [f.get('platform') if isinstance(f, dict) else f for f in failed_platforms]:
                        self.logger.warning(f"⚠️ Retry failed for {filename} on {platform} (attempt {attempt_number + 1}/5)")
                        
                        if self.notification_channel:
                            platform_result = platform_results.get(platform, {})
                            error = platform_result.get('error', 'Unknown error')
                            
                            # Normalize error message
                            normalized = self.uploader._normalize_error(platform, error)
                            user_friendly_error = normalized['user_message']
                            
                            backoff_delay = retry_manager.calculate_backoff_delay(attempt_number + 1)
                            next_retry = datetime.utcnow() + backoff_delay
                            
                            if attempt_number + 1 >= 5:
                                await self.notification_channel.send(
                                    f"❌ **Platform Failed After Max Retries**\n"
                                    f"📹 Filename: {filename}\n"
                                    f"👤 Account: {username}\n"
                                    f"❌ {platform.title()} failed after 5 attempts\n"
                                    f"📝 Error: {user_friendly_error}\n\n"
                                    f"⚠️ Manual intervention may be required"
                                )
                                
                                # Check if ALL platforms have completed (either success or permanent failure)
                                # Works for both scheduled posts and instant posts
                                db = SessionLocal()
                                try:
                                    # Get all platforms attempted for this file
                                    all_platform_attempts = db.query(PlatformUploadAttempt.platform).filter(
                                        and_(
                                            PlatformUploadAttempt.account_id == account_id,
                                            PlatformUploadAttempt.drive_file_id == file_id
                                        )
                                    ).distinct().all()
                                    
                                    attempted_platforms = [p[0] for p in all_platform_attempts]
                                    
                                    if attempted_platforms:
                                        # Check if all platforms are done
                                        all_done = True
                                        any_success = False
                                        
                                        for exp_platform in attempted_platforms:
                                            # Check for success
                                            has_success = db.query(PlatformUploadAttempt).filter(
                                                and_(
                                                    PlatformUploadAttempt.account_id == account_id,
                                                    PlatformUploadAttempt.drive_file_id == file_id,
                                                    PlatformUploadAttempt.platform == exp_platform,
                                                    PlatformUploadAttempt.success == True
                                                )
                                            ).first()
                                            
                                            if has_success:
                                                any_success = True
                                                continue
                                            
                                            # Check if permanently failed (attempt >= 5)
                                            latest_attempt = db.query(PlatformUploadAttempt).filter(
                                                and_(
                                                    PlatformUploadAttempt.account_id == account_id,
                                                    PlatformUploadAttempt.drive_file_id == file_id,
                                                    PlatformUploadAttempt.platform == exp_platform
                                                )
                                            ).order_by(PlatformUploadAttempt.timestamp.desc()).first()
                                            
                                            if not latest_attempt or latest_attempt.attempt_number < 5:
                                                all_done = False
                                                break
                                        
                                        if all_done:
                                            # Move to appropriate folder
                                            file_info = await loop.run_in_executor(
                                                self.executor,
                                                self.drive_monitor.get_file_info,
                                                file_id
                                            )
                                            
                                            if file_info:
                                                parent_folder_id = file_info.get('parents', [None])[0]
                                                if parent_folder_id:
                                                    if any_success:
                                                        # Partial success - move to Posted folder
                                                        folder_id = await loop.run_in_executor(
                                                            self.executor,
                                                            self.drive_monitor.get_or_create_posted_folder,
                                                            parent_folder_id
                                                        )
                                                        move_success = await loop.run_in_executor(
                                                            self.executor,
                                                            self.drive_monitor.move_file_to_folder,
                                                            file_id,
                                                            folder_id
                                                        )
                                                        if move_success:
                                                            self.logger.info(f"📁 Moved {filename} to Posted folder (partial success)")
                                                        else:
                                                            self.logger.error(f"❌ Failed to move {filename} to Posted folder - file will stay in current location")
                                finally:
                                    db.close()
                                
                                # LEGACY: Also check scheduled posts for backwards compatibility
                                if scheduled_post_id:
                                    db = SessionLocal()
                                    try:
                                        scheduled_post = db.query(ScheduledPost).filter(ScheduledPost.id == scheduled_post_id).first()
                                        if scheduled_post:
                                            expected_platforms = scheduled_post.platforms or []
                                            
                                            # Check if all platforms are done (successful or attempt 5 failed)
                                            all_done = True
                                            any_success = False
                                            
                                            for exp_platform in expected_platforms:
                                                # Check for success
                                                has_success = db.query(PlatformUploadAttempt).filter(
                                                    and_(
                                                        PlatformUploadAttempt.account_id == account_id,
                                                        PlatformUploadAttempt.drive_file_id == file_id,
                                                        PlatformUploadAttempt.platform == exp_platform,
                                                        PlatformUploadAttempt.success == True
                                                    )
                                                ).first()
                                                
                                                if has_success:
                                                    any_success = True
                                                    continue
                                                
                                                # Check if permanently failed (attempt 5)
                                                latest_attempt = db.query(PlatformUploadAttempt).filter(
                                                    and_(
                                                        PlatformUploadAttempt.account_id == account_id,
                                                        PlatformUploadAttempt.drive_file_id == file_id,
                                                        PlatformUploadAttempt.platform == exp_platform
                                                    )
                                                ).order_by(PlatformUploadAttempt.timestamp.desc()).first()
                                                
                                                if not latest_attempt or latest_attempt.attempt_number < 5:
                                                    all_done = False
                                                    break
                                            
                                            if all_done:
                                                # Move to appropriate folder
                                                file_info = await loop.run_in_executor(
                                                    self.executor,
                                                    self.drive_monitor.get_file_info,
                                                    file_id
                                                )
                                                
                                                if file_info:
                                                    parent_folder_id = file_info.get('parents', [None])[0]
                                                    if parent_folder_id:
                                                        if any_success:
                                                            # Partial success - at least one platform worked
                                                            # Move to Posted folder for visibility
                                                            folder_id = await loop.run_in_executor(
                                                                self.executor,
                                                                self.drive_monitor.get_or_create_posted_folder,
                                                                parent_folder_id
                                                            )
                                                            move_success = await loop.run_in_executor(
                                                                self.executor,
                                                                self.drive_monitor.move_file_to_folder,
                                                                file_id,
                                                                folder_id
                                                            )
                                                            if move_success:
                                                                self.logger.info(f"📁 Moved {filename} to Posted folder (partial success)")
                                                            else:
                                                                self.logger.error(f"❌ Failed to move {filename} to Posted folder - file will stay in current location")
                                    finally:
                                        db.close()
                            else:
                                await self.notification_channel.send(
                                    f"⏳ **Platform Retry Failed**\n"
                                    f"📹 Filename: {filename}\n"
                                    f"👤 Account: {username}\n"
                                    f"❌ {platform.title()} failed (attempt {attempt_number + 1}/5)\n"
                                    f"📝 Error: {user_friendly_error}\n\n"
                                    f"🔄 Next retry: {next_retry.strftime('%I:%M %p')}"
                                )
                    
                    try:
                        os.remove(video_path)
                    except:
                        pass
                        
                except Exception as e:
                    self.logger.error(f"Error processing retry for {retry_entry.get('filename', 'unknown')}: {e}")
            
            due_posts = self.scheduling_queue.get_due_posts()
            self.logger.info(f"🔍 Found {len(due_posts)} due posts to process")
            
            for post in due_posts:
                try:
                    username = post['username']
                    file_id = post['drive_file_id']
                    filename = post['filename']
                    post_id = post['id']
                    scheduled_at = post.get('scheduled_at')
                    
                    # CRITICAL: Mark as processing IMMEDIATELY to prevent race conditions
                    # If this post takes >60 seconds to process, the next scheduler loop
                    # iteration won't pick it up again
                    self.scheduling_queue.mark_as_processing(post_id)
                    
                    account = self.account_manager.get_account(username)
                    if not account:
                        self.scheduling_queue.mark_as_failed(post_id, "Account not found")
                        continue
                    
                    if not self.account_manager.can_post(username):
                        self.scheduling_queue.mark_as_failed(post_id, "KPI limit reached")
                        if self.notification_channel:
                            await self.notification_channel.send(
                                f"⚠️ Skipped scheduled post for **{username}** - KPI limit reached"
                            )
                        continue
                    
                    downloads_dir = self.config['storage']['downloads_dir']
                    video_path = os.path.join(downloads_dir, filename)
                    
                    # REMOVED: Don't announce until upload succeeds (prevents false "Posting..." spam)
                    
                    # Run blocking operations in thread executor to avoid blocking Discord event loop
                    loop = asyncio.get_event_loop()
                    
                    # Get account folder_id for scoped file search during refresh
                    folder_id = account.get('folder_id') or account.get('drive_folder_id')
                    
                    # Download video with automatic file ID refresh for stale IDs
                    result = await loop.run_in_executor(
                        self.executor, 
                        self.drive_monitor.download_video, 
                        file_id, 
                        video_path,
                        filename,
                        folder_id
                    )
                    
                    # If file ID was refreshed, update database with fresh ID
                    if result.get('success') and result.get('id_refreshed'):
                        new_file_id = result['file_id']
                        self.logger.info(f"File ID was stale. Updated with fresh ID: {new_file_id}")
                        
                        # Update scheduled post with fresh file ID
                        with SessionLocal() as db:
                            scheduled_post = db.query(ScheduledPost).filter(
                                ScheduledPost.id == post_id
                            ).first()
                            if scheduled_post:
                                scheduled_post.drive_file_id = new_file_id
                                db.commit()
                                self.logger.info(f"Updated scheduled post {post_id} with fresh file ID: {new_file_id}")
                    
                    if not result.get('success'):
                        # Get current attempt count from database to calculate retry delay
                        with SessionLocal() as session:
                            # Check if this post has any upload attempts yet
                            attempt_count = session.query(PlatformUploadAttempt).filter(
                                PlatformUploadAttempt.scheduled_post_id == post_id
                            ).count()
                            
                            # If no attempts yet, this is first download failure (attempt 1)
                            # If attempts exist, increment from max attempt number
                            if attempt_count == 0:
                                current_attempt = 1
                            else:
                                max_attempt = session.query(func.max(PlatformUploadAttempt.attempt_number)).filter(
                                    PlatformUploadAttempt.scheduled_post_id == post_id
                                ).scalar() or 0
                                current_attempt = max_attempt + 1
                        
                        # Calculate retry delay using same backoff as upload failures
                        if current_attempt >= 5:
                            # After 5 attempts, reschedule for 24 hours
                            retry_delay_minutes = 24 * 60
                            retry_str = "🔄 Will auto-reschedule for 24h later (infinite retries)"
                        else:
                            # Use exponential backoff
                            backoff_delays = {
                                1: 5,      # 5 minutes
                                2: 15,     # 15 minutes
                                3: 60,     # 1 hour
                                4: 180,    # 3 hours
                            }
                            retry_delay_minutes = backoff_delays.get(current_attempt, 360)  # default 6 hours
                            retry_str = f"🔄 Retry in {retry_delay_minutes} min (attempt {current_attempt})"
                        
                        # Reschedule for retry instead of marking as failed
                        self.scheduling_queue.reschedule_for_retry(
                            post_id, 
                            retry_delay_minutes, 
                            f"Download failed (attempt {current_attempt})"
                        )
                        
                        if self.notification_channel:
                            await self.notification_channel.send(
                                f"❌ **Download failed for {username}**: {filename}\n"
                                f"Reason: Could not download from Google Drive (file may be deleted)\n"
                                f"{retry_str}"
                            )
                        continue
                    
                    db_cta = SessionLocal()
                    caption_cta = None
                    try:
                        account_obj = db_cta.query(Account).filter(Account.username == username).first()
                        if account_obj:
                            caption_cta = account_obj.caption_cta
                    finally:
                        db_cta.close()
                    
                    captions = await loop.run_in_executor(
                        self.executor,
                        self.caption_generator.generate_all_platform_captions,
                        video_path,
                        username,
                        caption_cta
                    )
                    
                    # Get platforms from post (allows per-post platform selection)
                    # If post doesn't have platforms field (legacy posts), fall back to account platforms
                    post_platforms = post.get('platforms')
                    if post_platforms is None:
                        account = self.account_manager.get_account(username)
                        post_platforms = account.get('platforms', []) if account else []
                    
                    # FINAL DUPLICATE CHECK - Right before upload
                    # This is the bulletproof layer that prevents ANY duplicate from uploading
                    # Even if duplicate schedule entries slip through, they won't upload
                    with SessionLocal() as db:
                        account_obj = db.query(Account).filter(Account.username == username).first()
                        if account_obj:
                            already_posted = db.query(PostingHistory).filter(
                                PostingHistory.drive_file_id == file_id,
                                PostingHistory.account_id == account_obj.id,
                                PostingHistory.success == True
                            ).first()
                            
                            if already_posted:
                                self.logger.warning(
                                    f"🚫 FINAL CHECK - Skipping {filename}: Already posted successfully on {already_posted.timestamp}"
                                )
                                # Mark as posted in schedule to prevent retry
                                self.scheduling_queue.mark_as_posted(post_id)
                                continue  # Skip to next post
                    
                    result = await loop.run_in_executor(
                        self.executor,
                        self.uploader.upload_video,
                        video_path,
                        captions,
                        username,
                        post_platforms,
                        file_id,
                        post_id
                    )
                    
                    successful_platforms = result.get('successful_platforms', [])
                    failed_platforms = result.get('failed_platforms', [])
                    requested_platforms = post_platforms
                    
                    if successful_platforms and not failed_platforms:
                        self.scheduling_queue.mark_as_posted(post_id)
                        self.account_manager.record_post(username, successful_platforms)
                        self.logger.info(f"✅ All platforms successful for {filename}: {successful_platforms}")
                        
                        # LAYER 2: Auto-cleanup duplicate schedule entries after successful upload
                        try:
                            db_cleanup = SessionLocal()
                            try:
                                # Find account ID for this username
                                account = db_cleanup.query(Account).filter(Account.username == username).first()
                                if account:
                                    # Query for other pending entries with same drive_file_id + account_id
                                    duplicate_schedules = db_cleanup.query(ScheduledPost).filter(
                                        ScheduledPost.drive_file_id == file_id,
                                        ScheduledPost.account_id == account.id,
                                        ScheduledPost.status == 'pending',
                                        ScheduledPost.id != post_id  # Exclude the current post we just marked as posted
                                    ).all()
                                    
                                    if duplicate_schedules:
                                        for dup_post in duplicate_schedules:
                                            self.logger.warning(
                                                f"🧹 LAYER 2 - Removed duplicate pending entry for {dup_post.filename} "
                                                f"(account: {username}, file_id: {file_id})"
                                            )
                                            db_cleanup.delete(dup_post)
                                        db_cleanup.commit()
                                        self.logger.info(f"🧹 LAYER 2 - Cleaned up {len(duplicate_schedules)} duplicate schedule entries")
                            finally:
                                db_cleanup.close()
                        except Exception as cleanup_err:
                            self.logger.error(f"Error in Layer 2 duplicate cleanup: {cleanup_err}")
                        
                        if self.notification_channel:
                            platform_results = result.get('platform_results', {})
                            skip_reasons = result.get('skip_reasons', {})
                            platform_status = self.format_platform_status(
                                platform_results,
                                requested_platforms=requested_platforms,
                                scheduled_post_id=post_id,
                                skip_reasons=skip_reasons,
                                username=username
                            )
                            
                            await self.notification_channel.send(
                                f"✅ **Video Posted Successfully!**\n"
                                f"📹 Filename: {filename}\n"
                                f"👤 Account: {username}\n\n"
                                f"{platform_status}"
                            )
                        
                        # FIXED: Move to "Posted" folder ONLY on full success
                        file_info = await loop.run_in_executor(
                            self.executor,
                            self.drive_monitor.get_file_info,
                            file_id
                        )
                        if file_info:
                            parent_folder_id = file_info.get('parents', [None])[0]
                            if parent_folder_id:
                                posted_folder_id = await loop.run_in_executor(
                                    self.executor,
                                    self.drive_monitor.get_or_create_posted_folder,
                                    parent_folder_id
                                )
                                move_success = await loop.run_in_executor(
                                    self.executor,
                                    self.drive_monitor.move_file_to_folder,
                                    file_id,
                                    posted_folder_id
                                )
                                if move_success:
                                    self.logger.info(f"📁 Moved {filename} to Posted folder")
                                else:
                                    self.logger.error(f"❌ Failed to move {filename} to Posted folder - file will stay in current location")
                    elif successful_platforms and failed_platforms:
                        self.scheduling_queue.mark_post_partial(post_id, successful_platforms, failed_platforms)
                        self.account_manager.record_post(username, successful_platforms)
                        failed_list = [f['platform'] for f in failed_platforms] if isinstance(failed_platforms[0] if failed_platforms else None, dict) else failed_platforms
                        self.logger.warning(f"⚠️ Partial success for {filename}: {successful_platforms} ✅, {failed_list} ❌")
                        
                        if self.notification_channel:
                            platform_results = result.get('platform_results', {})
                            skip_reasons = result.get('skip_reasons', {})
                            platform_status = self.format_platform_status(
                                platform_results,
                                requested_platforms=requested_platforms,
                                scheduled_post_id=post_id,
                                skip_reasons=skip_reasons,
                                username=username
                            )
                            
                            await self.notification_channel.send(
                                f"⚠️ **Partial Upload Success**\n"
                                f"📹 Filename: {filename}\n"
                                f"👤 Account: {username}\n\n"
                                f"{platform_status}\n\n"
                                f"🔄 Will retry failed platforms automatically"
                            )
                    elif not successful_platforms and failed_platforms:
                        error_msg = f"All platforms failed: {', '.join([f['platform'] for f in failed_platforms] if isinstance(failed_platforms[0] if failed_platforms else None, dict) else failed_platforms)}"
                        self.scheduling_queue.mark_as_failed(post_id, error_msg)
                        self.logger.error(f"❌ All platforms failed for {filename}")
                        
                        if self.notification_channel:
                            platform_results = result.get('platform_results', {})
                            skip_reasons = result.get('skip_reasons', {})
                            platform_status = self.format_platform_status(
                                platform_results,
                                requested_platforms=requested_platforms,
                                scheduled_post_id=post_id,
                                skip_reasons=skip_reasons,
                                username=username
                            )
                            
                            await self.notification_channel.send(
                                f"❌ **Upload Failed**\n"
                                f"📹 Filename: {filename}\n"
                                f"👤 Account: {username}\n\n"
                                f"{platform_status}\n\n"
                                f"🔄 Will retry failed platforms automatically"
                            )
                    elif not successful_platforms and not failed_platforms:
                        error_msg = result.get('error', 'Unknown error')
                        self.scheduling_queue.mark_as_failed(post_id, error_msg)
                        
                        if self.notification_channel:
                            # Check if this is an auto_skipped case (all platforms skipped before upload)
                            if result.get('auto_skipped') or result.get('skip_reasons'):
                                platform_results = result.get('platform_results', {})
                                skip_reasons = result.get('skip_reasons', {})
                                platform_status = self.format_platform_status(
                                    platform_results,
                                    requested_platforms=requested_platforms,
                                    scheduled_post_id=post_id,
                                    skip_reasons=skip_reasons,
                                    username=username
                                )
                                
                                await self.notification_channel.send(
                                    f"⏭️ **Upload Skipped**\n"
                                    f"📹 Filename: {filename}\n"
                                    f"👤 Account: {username}\n\n"
                                    f"{platform_status}\n\n"
                                    f"🔄 Will retry when slots are available"
                                )
                            else:
                                await self.notification_channel.send(
                                    f"❌ **Upload failed for {username}**: {filename}\n"
                                    f"Reason: {error_msg}"
                                )
                    
                    try:
                        os.remove(video_path)
                    except:
                        pass
                    
                except Exception as e:
                    self.logger.error(f"Error processing scheduled post: {e}")
                    self.scheduling_queue.mark_as_failed(post_id, str(e))
                    if self.notification_channel:
                        await self.notification_channel.send(
                            f"❌ **Error processing post for {username}**: {filename}\n"
                            f"Reason: {str(e)}"
                        )
                
        except Exception as e:
            self.logger.error(f"Error in scheduler loop: {e}")
    
    @scheduler_loop.before_loop
    async def before_scheduler_loop(self):
        """Wait until bot is ready"""
        await self.wait_until_ready()
    
    @tasks.loop(minutes=15)
    async def cleanup_duplicate_schedules(self):
        """LAYER 3: Periodic cleanup task to remove duplicate schedule entries
        
        Runs every 15 minutes to find and delete scheduled_posts entries (status='pending')
        where the same drive_file_id + account_id already exists in posting_history with success=true.
        
        This is a safety net to catch any duplicates that slipped through Layers 1 and 2.
        """
        try:
            db = SessionLocal()
            try:
                # Find all pending scheduled posts
                pending_posts = db.query(ScheduledPost).filter(
                    ScheduledPost.status == 'pending'
                ).all()
                
                duplicates_found = 0
                duplicates_removed = []
                
                for post in pending_posts:
                    # Check if this video was already successfully posted
                    history_entry = db.query(PostingHistory).filter(
                        PostingHistory.drive_file_id == post.drive_file_id,
                        PostingHistory.account_id == post.account_id,
                        PostingHistory.success == True
                    ).first()
                    
                    if history_entry:
                        # Found a duplicate - this scheduled post is for a video already posted
                        duplicates_found += 1
                        posted_date = history_entry.timestamp.strftime('%Y-%m-%d %I:%M %p')
                        
                        duplicates_removed.append({
                            'filename': post.filename,
                            'username': post.account.username,
                            'posted_date': posted_date
                        })
                        
                        # Delete the duplicate scheduled post
                        db.delete(post)
                
                # Commit all deletions
                if duplicates_found > 0:
                    db.commit()
                    self.logger.warning(
                        f"🧹 LAYER 3 - Periodic cleanup found and removed {duplicates_found} duplicate schedule entries"
                    )
                    
                    # Log details of each duplicate removed
                    for dup in duplicates_removed:
                        self.logger.info(
                            f"🧹 LAYER 3 - Removed duplicate: {dup['filename']} for {dup['username']} "
                            f"(already posted on {dup['posted_date']})"
                        )
                else:
                    self.logger.debug("🧹 LAYER 3 - Periodic cleanup: No duplicates found")
                    
            finally:
                db.close()
        except Exception as e:
            self.logger.error(f"Error in Layer 3 periodic duplicate cleanup: {e}")
    
    @cleanup_duplicate_schedules.before_loop
    async def before_cleanup_duplicate_schedules(self):
        """Wait until bot is ready before starting cleanup task"""
        await self.wait_until_ready()
    
    @tasks.loop(seconds=30)
    async def update_accounts_cache(self):
        """Background task to update accounts cache for fast autocomplete"""
        try:
            db = SessionLocal()
            try:
                result = db.execute(text("SELECT username FROM accounts ORDER BY username"))
                self._accounts_cache = [row[0] for row in result]
            finally:
                db.close()
        except Exception as e:
            self.logger.error(f"Failed to update accounts cache: {e}")
    
    @update_accounts_cache.before_loop
    async def before_update_accounts_cache(self):
        """Wait until bot is ready before starting cache update task"""
        await self.wait_until_ready()
    
    @tasks.loop(minutes=10)
    async def drive_monitor_loop(self):
        """Background task to monitor Google Drive for new videos"""
        try:
            self.logger.info("🔍 Checking Google Drive for new videos across all accounts...")
            
            accounts = self.account_manager.list_accounts()
            total_new = 0
            
            for username in accounts:
                try:
                    await asyncio.sleep(0.5)
                    
                    account = self.account_manager.get_account(username)
                    if not account:
                        continue
                    
                    folder_id = account.get('scheduled_folder_id')
                    if not folder_id:
                        self.logger.debug(f"No scheduled_folder_id configured for {username}, skipping auto-monitoring")
                        continue
                    
                    videos = await asyncio.to_thread(
                        self.drive_monitor.get_videos_from_folder,
                        folder_id,
                        recursive=True
                    )
                    
                    if not videos:
                        continue
                    
                    self.logger.info(f"📁 Found {len(videos)} video(s) in scheduled folder for {username}")
                    
                    file_ids = [v['id'] for v in videos]
                    filenames = [v['name'] for v in videos]
                    
                    platforms = account.get('platforms', ['tiktok', 'youtube', 'instagram'])
                    
                    scheduled_posts = await asyncio.to_thread(
                        self.scheduling_queue.schedule_posts,
                        username=username,
                        drive_file_ids=file_ids,
                        filenames=filenames,
                        platforms=platforms
                    )
                    
                    if scheduled_posts:
                        self.logger.info(f"✅ Auto-scheduled {len(scheduled_posts)} new video(s) for {username}")
                        total_new += len(scheduled_posts)
                    
                    await asyncio.sleep(1)
                
                except Exception as e:
                    self.logger.error(f"Error monitoring {username}: {e}")
                    await asyncio.sleep(0.5)
            
            if total_new > 0:
                self.logger.info(f"✅ Auto-scheduled {total_new} new video(s) across all accounts")
        
        except Exception as e:
            self.logger.error(f"Error in drive monitor loop: {e}")
            import traceback
            self.logger.error(f"Traceback: {traceback.format_exc()}")
    
    @drive_monitor_loop.before_loop
    async def before_drive_monitor(self):
        """Wait until bot is ready before starting"""
        await self.wait_until_ready()
    
    async def on_ready(self):
        """Called when bot is ready"""
        self.logger.info(f'Bot logged in as {self.user.name}')
        print(f'✅ Bot is ready! Logged in as {self.user.name}')
        print(f'📅 Scheduler is running (checking every minute)')
        
        stuck_count = self.scheduling_queue.reset_stuck_processing_posts(timeout_minutes=5)
        if stuck_count > 0:
            self.logger.warning(f"Reset {stuck_count} stuck processing posts on startup")
            print(f'⚠️ Reset {stuck_count} stuck processing posts')
        
        stuck_posts = self.scheduling_queue.get_stuck_posts()
        if stuck_posts:
            for post in stuck_posts:
                self.logger.warning(f"🔄 Rescheduling stuck post: {post['filename']} for {post['username']}")
                self.scheduling_queue.reschedule_now(post['id'])
            print(f'🔄 Rescheduled {len(stuck_posts)} stuck posts')
        
        if not self.scheduler_loop.is_running():
            self.scheduler_loop.start()
        
        # Start the drive monitoring loop
        if not self.drive_monitor_loop.is_running():
            self.drive_monitor_loop.start()
            self.logger.info("📡 Auto Drive monitoring started (checks every 10 minutes)")
            print(f'📡 Auto Drive monitoring started (checks every 10 minutes)')
        
        # Start Layer 3 periodic duplicate cleanup task
        if not self.cleanup_duplicate_schedules.is_running():
            self.cleanup_duplicate_schedules.start()
            self.logger.info("🧹 Started Layer 3 periodic duplicate cleanup (runs every 15 minutes)")
            print(f'🧹 Layer 3 duplicate cleanup task started (runs every 15 minutes)')
        
        # Prime accounts cache immediately on startup
        try:
            db = SessionLocal()
            try:
                result = db.execute(text("SELECT username FROM accounts ORDER BY username"))
                self._accounts_cache = [row[0] for row in result]
                self.logger.info(f"📋 Primed accounts cache with {len(self._accounts_cache)} usernames")
            finally:
                db.close()
        except Exception as e:
            self.logger.error(f"Failed to prime accounts cache: {e}")
        
        # Start accounts cache update task
        if not self.update_accounts_cache.is_running():
            self.update_accounts_cache.start()
            self.logger.info("📋 Started accounts cache update (runs every 30s for fast autocomplete)")
        
        print(f'📡 Syncing slash commands to {len(self.guilds)} guild(s)...')
        self.logger.info(f"Attempting guild sync for {len(self.guilds)} guilds")
        
        for guild in self.guilds:
            try:
                self.tree.copy_global_to(guild=guild)
                synced = await self.tree.sync(guild=guild)
                self.logger.info(f"✅ Guild-specific sync completed for {guild.name}: {len(synced)} commands")
                print(f'✅ Slash commands synced to {guild.name} ({len(synced)} commands) - commands ready instantly!')
            except Exception as e:
                self.logger.error(f"❌ SYNC FAILURE for guild {guild.name} (ID: {guild.id})")
                self.logger.error(f"   Error type: {type(e).__name__}")
                self.logger.error(f"   Error message: {e}")
                if hasattr(e, 'original'):
                    self.logger.error(f"   Original error: {e.original}")
                if hasattr(e, '__traceback__'):
                    import traceback
                    self.logger.error(f"   Traceback: {''.join(traceback.format_tb(e.__traceback__))}")
                print(f'❌ SYNC FAILED for {guild.name}: {e}')
                raise
        
        for guild in self.guilds:
            channel = guild.get_channel(self.allowed_channel_id)
            if channel and channel.permissions_for(guild.me).send_messages:
                self.notification_channel = channel
                
                accounts = self.account_manager.list_accounts()
                
                embed = discord.Embed(
                    title="🤖 Auto-Repost Bot is LIVE!",
                    description="Multi-account video scheduling system ready",
                    color=discord.Color.green()
                )
                embed.add_field(name="Status", value="✅ Online", inline=True)
                embed.add_field(name="Scheduler", value="🟢 Active (checks every minute)", inline=True)
                embed.add_field(name="Accounts", value=str(len(accounts)), inline=True)
                
                if accounts:
                    # Split accounts into multiple fields for better readability (max 3 accounts per field)
                    accounts_per_field = 3
                    loop = asyncio.get_event_loop()
                    
                    for i in range(0, len(accounts), accounts_per_field):
                        account_batch = accounts[i:i+accounts_per_field]
                        kpi_lines = []
                        
                        for acc in account_batch:
                            # Run ALL DB queries in background thread to avoid blocking the bot
                            account_config = await loop.run_in_executor(self.executor, self.account_manager.get_account, acc)
                            if not account_config:
                                continue
                            
                            status = await loop.run_in_executor(self.executor, self.account_manager.get_kpi_status, acc)
                            scheduled_today = await loop.run_in_executor(self.executor, self.scheduling_queue.count_scheduled_posts_today, acc)
                            
                            # Show enhanced per-platform summary
                            platform_summary = []
                            
                            if status:
                                for p, pstatus in status['platforms'].items():
                                    emoji = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸', 'x': '𝕏', 'threads': '🧵'}.get(p, '📱')
                                    posted = pstatus['posts']
                                    
                                    if pstatus['limit'] == 'Unlimited':
                                        platform_summary.append(f"{emoji}{posted}")
                                    else:
                                        limit = pstatus['limit']
                                        remaining = max(limit - posted, 0)
                                        platform_summary.append(f"{emoji}{posted}/{limit}({remaining} left)")
                            else:
                                # New account with no posts yet - show all zeros
                                for p in account_config.get('platforms', []):
                                    emoji = {'tiktok': '🎵', 'youtube': '📺', 'instagram': '📸', 'x': '𝕏', 'threads': '🧵'}.get(p, '📱')
                                    limit = account_config.get('kpi_limit', 10)
                                    platform_summary.append(f"{emoji}0/{limit}({limit} left)")
                            
                            # Format: Account name on one line, platforms on next line with indent
                            account_line = f"**{acc}**\n    {' | '.join(platform_summary)}"
                            if scheduled_today > 0:
                                account_line += f"\n    📅 {scheduled_today} scheduled today"
                            kpi_lines.append(account_line)
                        
                        kpi_status = "\n\n".join(kpi_lines)
                        if kpi_status:
                            field_num = (i // accounts_per_field) + 1
                            field_name = f"📊 Accounts {i+1}-{min(i+accounts_per_field, len(accounts))}" if len(accounts) > accounts_per_field else "📊 24-Hour KPIs"
                            embed.add_field(name=field_name, value=kpi_status, inline=False)
                
                embed.add_field(
                    name="📁 Auto-Organization",
                    value="✅ Videos automatically moved to 'Posted' folder after upload",
                    inline=False
                )
                embed.set_footer(text="Ready to schedule your videos! Use slash commands (/) to see all options")
                
                await channel.send(embed=embed)
                self.logger.info(f"Sent startup notification to {channel.name}")
                break


def run_bot_v2(config: Dict):
    """Run the V2 Discord bot"""
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler(os.path.join(config['storage']['logs_dir'], 'bot.log')),
            logging.StreamHandler()
        ]
    )
    
    bot = AutoRepostBotV2(config)
    bot.run(config['discord']['bot_token'])
