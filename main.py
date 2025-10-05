#!/usr/bin/env python3
"""
Auto-Repost Tool - Replit Version
Main Entry Point for Replit
"""

import os
import sys
import logging
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler

# Add current directory to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config_replit import get_config_from_env, save_google_credentials_from_env
from discord_bot_v2 import run_bot_v2
from account_manager import AccountManager


class HealthCheckHandler(BaseHTTPRequestHandler):
    """Simple HTTP health check endpoint for deployment"""
    
    def do_GET(self):
        if self.path == '/' or self.path == '/health':
            self.send_response(200)
            self.send_header('Content-type', 'text/plain')
            self.end_headers()
            self.wfile.write(b'Discord Bot Running')
        else:
            self.send_response(404)
            self.end_headers()
    
    def log_message(self, format, *args):
        # Suppress HTTP server logs
        pass


def start_health_server(port=8080):
    """Start HTTP health check server in background thread"""
    server = HTTPServer(('0.0.0.0', port), HealthCheckHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print(f"✅ Health check server started on port {port}")
    return server


def setup_directories(config: dict):
    """Create necessary directories"""
    dirs = [
        config['storage']['downloads_dir'],
        config['storage']['temp_dir'],
        config['storage']['logs_dir'],
        os.path.dirname(config['storage']['processed_files'])
    ]
    
    for directory in dirs:
        os.makedirs(directory, exist_ok=True)


def main():
    """Main entry point for Replit"""
    print("=" * 60)
    print("🤖 Auto-Repost Tool - Replit Edition")
    print("=" * 60)
    print()
    
    # Check for environment variables
    print("📋 Checking configuration...")
    
    required_vars = [
        'GOOGLE_CREDENTIALS_JSON',
        'OPENAI_API_KEY',
        'UPLOAD_POST_API_KEY',
        'DISCORD_BOT_TOKEN'
    ]
    
    missing = []
    for var in required_vars:
        if not os.getenv(var):
            missing.append(var)
    
    if missing:
        print("❌ Missing required secrets in Replit:")
        for var in missing:
            print(f"   - {var}")
        print()
        print("Please add these in the Secrets tab (🔒 icon in left sidebar)")
        sys.exit(1)
    
    print("✅ All secrets found!")
    print()
    
    # Save Google credentials
    print("📁 Setting up Google credentials...")
    
    # Check if credentials.json already exists
    config_dir = 'config'
    creds_file = os.path.join(config_dir, 'credentials.json')
    
    if os.path.exists(creds_file):
        print("✅ Google credentials file found")
    else:
        if save_google_credentials_from_env():
            print("✅ Google credentials saved")
        else:
            print("❌ Failed to save Google credentials")
            sys.exit(1)
    print()
    
    # Load config
    print("⚙️ Loading configuration...")
    config = get_config_from_env()
    print(f"✅ Configuration loaded")
    print(f"   Source: Google Drive")
    print(f"   Platforms: {', '.join(config['platforms']['enabled'])}")
    print(f"   AI Voice: {config['ai_caption']['brand_voice']}")
    print()
    
    # Setup directories
    print("📁 Setting up directories...")
    setup_directories(config)
    print("✅ Directories ready")
    print()
    
    # Initialize first account
    print("👤 Initializing accounts...")
    account_manager = AccountManager()
    
    # Add default account if not exists
    if 'aifunnymeme' not in account_manager.list_accounts():
        account_manager.add_account(
            username='aifunnymeme',
            kpi_limit=10,
            platforms=['tiktok', 'youtube', 'instagram']
        )
        print("✅ Initialized account: aifunnymeme (KPI: 10)")
    else:
        print("✅ Account 'aifunnymeme' already configured")
    print()
    
    # Start health check server for deployment
    print("🏥 Starting health check server...")
    health_server = start_health_server(port=8080)
    print()
    
    # Start bot
    print("🚀 Starting Discord bot V2 (Multi-account + Scheduling)...")
    print("   Use /help in Discord to see available commands")
    print()
    print("⚠️ FIRST RUN: You'll need to authenticate with Google")
    print("   A URL will appear - open it and grant access")
    print()
    
    try:
        run_bot_v2(config)
    except KeyboardInterrupt:
        print("\n👋 Shutting down...")
        health_server.shutdown()
    except Exception as e:
        print(f"\n❌ Error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == '__main__':
    main()
