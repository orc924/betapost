"""
Discord Bot Module
Provides Discord interface for managing the auto-repost tool
"""

import os
import logging
import asyncio
import discord
from discord.ext import commands, tasks
from typing import Dict

from google_drive_monitor import GoogleDriveMonitor
from ai_caption_generator import AICaptionGenerator
from safe_uploader import SafeMultiPlatformUploader


class AutoRepostBot(commands.Bot):
    """Discord bot for managing auto-repost functionality"""
    
    def __init__(self, config: Dict):
        """Initialize the bot"""
        intents = discord.Intents.default()
        intents.message_content = True
        
        super().__init__(command_prefix='/', intents=intents)
        
        self.config = config
        self.drive_monitor = GoogleDriveMonitor(config)
        self.caption_generator = AICaptionGenerator(config)
        self.uploader = SafeMultiPlatformUploader(config)
        
        self.monitoring_active = False
        self.polling_interval = config['google_drive']['polling_interval_minutes']
        self.notification_channel = None
        
        self.logger = logging.getLogger('AutoRepostBot')
        self.add_commands()
    
    def add_commands(self):
        """Add bot commands"""
        
        @self.command(name='start', help='Start automated monitoring')
        async def start_monitoring(ctx):
            """Start automated Google Drive monitoring"""
            if self.monitoring_active:
                await ctx.send("✅ Monitoring is already active!")
                return
            
            self.monitoring_active = True
            self.notification_channel = ctx.channel
            if not self.monitor_loop.is_running():
                self.monitor_loop.start()
            
            await ctx.send(
                f"🚀 **Auto-repost monitoring started!**\n"
                f"📁 Monitoring: Google Drive folder\n"
                f"⏱️ Checking every {self.polling_interval} minutes\n"
                f"📤 Posting to: {', '.join(self.config['platforms']['enabled'])}\n"
                f"🤖 AI Captions: Enabled ({self.config['ai_caption']['brand_voice']} voice)\n"
                f"📢 Post notifications will be sent to this channel"
            )
        
        @self.command(name='stop', help='Stop automated monitoring')
        async def stop_monitoring(ctx):
            """Stop automated monitoring"""
            if not self.monitoring_active:
                await ctx.send("⚠️ Monitoring is not active!")
                return
            
            self.monitoring_active = False
            await ctx.send("⏸️ **Auto-repost monitoring stopped!**")
        
        @self.command(name='status', help='Check bot status')
        async def check_status(ctx):
            """Check current status"""
            status = "🟢 Running" if self.monitoring_active else "🔴 Stopped"
            
            stats = self.uploader.get_daily_stats()
            
            embed = discord.Embed(
                title="🤖 Auto-Repost Bot Status",
                color=discord.Color.green() if self.monitoring_active else discord.Color.red()
            )
            embed.add_field(name="Status", value=status, inline=False)
            embed.add_field(name="Source", value="Google Drive", inline=False)
            embed.add_field(name="Polling Interval", value=f"{self.polling_interval} minutes", inline=True)
            embed.add_field(name="AI Captions", value=f"Enabled ({self.config['ai_caption']['brand_voice']} voice)", inline=False)
            
            stats_text = ""
            for platform, data in stats.items():
                stats_text += f"**{platform.title()}:** {data['posts_today']}/{data['daily_limit']} "
                stats_text += f"({data['remaining']} remaining)\n"
            
            embed.add_field(name="📊 Today's Posting Stats", value=stats_text or "No posts yet today", inline=False)
            
            await ctx.send(embed=embed)
        
        @self.command(name='upload', help='Manually upload a video from Google Drive')
        async def manual_upload(ctx, file_id: str = None):
            """Manually upload a specific video"""
            if file_id is None:
                await ctx.send("❌ Please provide a Google Drive file ID!\nUsage: `/upload <file_id>`")
                return
            
            await ctx.send(f"⏳ Processing video: {file_id}")
            
            try:
                downloads_dir = self.config['storage']['downloads_dir']
                video_path = os.path.join(downloads_dir, f"{file_id}.mp4")
                
                success = self.drive_monitor.download_video(file_id, video_path)
                
                if not success:
                    await ctx.send("❌ Failed to download video from Google Drive")
                    return
                
                await ctx.send("🤖 Generating AI captions...")
                
                if self.config['ai_caption']['enabled']:
                    captions = self.caption_generator.generate_all_platform_captions(video_path)
                else:
                    universal = self.config['ai_caption']['fallback_caption']
                    captions = {p: universal for p in self.config['platforms']['enabled']}
                
                await ctx.send("📤 Uploading to platforms...")
                
                result = self.uploader.upload_video(video_path, captions)
                
                if result['success']:
                    platforms_str = ', '.join(result['platforms'])
                    msg = f"✅ **Upload successful!**\n📤 Posted to: {platforms_str}"
                    
                    if result.get('skipped_platforms'):
                        skipped = ', '.join(result['skipped_platforms'])
                        msg += f"\n⚠️ Skipped (daily limit): {skipped}"
                    
                    await ctx.send(msg)
                else:
                    await ctx.send(f"❌ Upload failed: {result.get('error')}")
                
            except Exception as e:
                self.logger.error(f"Error in manual upload: {e}")
                await ctx.send(f"❌ Error: {str(e)}")
        
        @self.command(name='stats', help='Show detailed posting statistics')
        async def show_stats(ctx):
            """Show detailed statistics"""
            stats = self.uploader.get_daily_stats()
            history = self.uploader.get_posting_history(days=7)
            
            embed = discord.Embed(title="📊 Posting Statistics", color=discord.Color.blue())
            
            today_text = ""
            for platform, data in stats.items():
                emoji = "✅" if data['can_post'] else "🚫"
                today_text += f"{emoji} **{platform.title()}:** {data['posts_today']}/{data['daily_limit']}\n"
            
            embed.add_field(name="Today's Posts", value=today_text, inline=False)
            embed.add_field(name="Last 7 Days", value=f"Total posts: {len(history)}", inline=False)
            
            await ctx.send(embed=embed)
        
        @self.command(name='setvoice', help='Change AI caption brand voice')
        async def set_voice(ctx, voice: str = None):
            """Change brand voice for AI captions"""
            voices = ['energetic', 'professional', 'casual', 'funny', 'inspirational']
            
            if voice is None or voice not in voices:
                await ctx.send(
                    f"❌ Please specify a valid voice!\n"
                    f"Available: {', '.join(voices)}\n"
                    f"Usage: `/setvoice <voice>`"
                )
                return
            
            self.config['ai_caption']['brand_voice'] = voice
            self.caption_generator.brand_voice = voice
            
            await ctx.send(f"✅ Brand voice changed to: **{voice}**")
        
        @self.command(name='preview', help='Preview AI-generated caption for a video')
        async def preview_caption(ctx, file_id: str = None):
            """Preview AI caption without uploading"""
            if file_id is None:
                await ctx.send("❌ Please provide a Google Drive file ID!")
                return
            
            await ctx.send("⏳ Generating preview...")
            
            try:
                downloads_dir = self.config['storage']['downloads_dir']
                video_path = os.path.join(downloads_dir, f"{file_id}_preview.mp4")
                
                success = self.drive_monitor.download_video(file_id, video_path)
                
                if not success:
                    await ctx.send("❌ Failed to download video")
                    return
                
                captions = self.caption_generator.generate_all_platform_captions(video_path)
                
                embed = discord.Embed(
                    title="🤖 AI-Generated Captions Preview",
                    color=discord.Color.purple()
                )
                
                for platform, caption in captions.items():
                    embed.add_field(
                        name=f"📱 {platform.title()}",
                        value=caption[:1024],
                        inline=False
                    )
                
                await ctx.send(embed=embed)
                
                os.remove(video_path)
                
            except Exception as e:
                self.logger.error(f"Error in preview: {e}")
                await ctx.send(f"❌ Error: {str(e)}")
        
        @self.command(name='commands', help='Show available commands')
        async def show_commands(ctx):
            """Show help information"""
            embed = discord.Embed(
                title="🤖 Auto-Repost Bot Commands",
                description="Automatically post videos from Google Drive with AI captions",
                color=discord.Color.blue()
            )
            
            commands_list = [
                ("**/start**", "Start automated monitoring of Google Drive"),
                ("**/stop**", "Stop automated monitoring"),
                ("**/status**", "Check bot status and posting stats"),
                ("**/upload <file_id>**", "Manually upload a specific video"),
                ("**/stats**", "Show detailed posting statistics"),
                ("**/preview <file_id>**", "Preview AI captions without uploading"),
                ("**/setvoice <voice>**", "Change AI caption brand voice"),
                ("**/commands**", "Show this help message")
            ]
            
            for cmd, desc in commands_list:
                embed.add_field(name=cmd, value=desc, inline=False)
            
            embed.add_field(
                name="🎨 Available Voices",
                value="energetic, professional, casual, funny, inspirational",
                inline=False
            )
            
            embed.set_footer(text="All commands are available to everyone • Stay under daily limits!")
            
            await ctx.send(embed=embed)
    
    async def _send_post_notifications(self, filename: str, result: Dict):
        """Send Discord notifications for successful posts"""
        try:
            api_response = result.get('response', {})
            platforms = result.get('platforms', [])
            platform_usernames = self.config['platforms'].get('usernames', {})
            
            for platform in platforms:
                platform_name = platform.capitalize()
                username = platform_usernames.get(platform, '')
                
                video_url = None
                if isinstance(api_response, dict) and 'results' in api_response:
                    platform_result = api_response.get('results', {}).get(platform, {})
                    video_url = platform_result.get('url')
                
                account_info = f" (@{username})" if username else ""
                
                if video_url:
                    message = f"✅ **{platform_name}**{account_info} post completed: {video_url}"
                else:
                    message = f"✅ **{platform_name}**{account_info} post completed"
                
                await self.notification_channel.send(message)
                
        except Exception as e:
            self.logger.error(f"Error sending notification: {e}")
    
    @tasks.loop(minutes=1)
    async def monitor_loop(self):
        """Background task to monitor Google Drive"""
        if not self.monitoring_active:
            return
        
        try:
            self.logger.info("Checking Google Drive for new videos...")
            
            new_videos = self.drive_monitor.get_new_videos()
            
            if not new_videos:
                return
            
            self.logger.info(f"Found {len(new_videos)} new video(s)")
            
            for video in new_videos:
                try:
                    file_id = video['id']
                    filename = video['name']
                    
                    self.logger.info(f"Processing: {filename}")
                    
                    downloads_dir = self.config['storage']['downloads_dir']
                    video_path = os.path.join(downloads_dir, filename)
                    
                    success = self.drive_monitor.download_video(file_id, video_path)
                    
                    if not success:
                        self.logger.error(f"Failed to download: {filename}")
                        continue
                    
                    caption_from_drive = video.get('description', '')
                    
                    if caption_from_drive and not self.config['ai_caption'].get('auto_generate', True):
                        captions = {p: caption_from_drive for p in self.config['platforms']['enabled']}
                    else:
                        self.logger.info("Generating AI captions...")
                        captions = self.caption_generator.generate_all_platform_captions(video_path)
                    
                    result = self.uploader.upload_video(video_path, captions)
                    
                    if result['success']:
                        self.drive_monitor.mark_as_processed(file_id)
                        platforms_str = ', '.join(result['platforms'])
                        self.logger.info(f"Successfully posted to: {platforms_str}")
                        
                        if self.notification_channel:
                            await self._send_post_notifications(filename, result)
                    else:
                        self.logger.error(f"Upload failed: {result.get('error')}")
                    
                    try:
                        os.remove(video_path)
                    except:
                        pass
                    
                except Exception as e:
                    self.logger.error(f"Error processing video: {e}")
                    
        except Exception as e:
            self.logger.error(f"Error in monitor loop: {e}")
    
    @monitor_loop.before_loop
    async def before_monitor_loop(self):
        """Wait until bot is ready"""
        await self.wait_until_ready()
    
    async def on_ready(self):
        """Called when bot is ready"""
        self.logger.info(f'Bot logged in as {self.user.name}')
        print(f'✅ Bot is ready! Logged in as {self.user.name}')


def run_bot(config: Dict):
    """Run the Discord bot"""
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler(os.path.join(config['storage']['logs_dir'], 'bot.log')),
            logging.StreamHandler()
        ]
    )
    
    bot = AutoRepostBot(config)
    bot.run(config['discord']['bot_token'])
