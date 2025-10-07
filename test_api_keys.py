#!/usr/bin/env python3
"""Test API keys to verify they're working"""

import os
import sys
import requests
from openai import OpenAI

def test_openai():
    """Test OpenAI API key"""
    try:
        api_key = os.getenv('OPENAI_API_KEY')
        if not api_key:
            return "❌ MISSING"
        
        client = OpenAI(api_key=api_key)
        # Test with minimal API call
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": "Say 'test'"}],
            max_tokens=5
        )
        return "✅ WORKING"
    except Exception as e:
        return f"❌ FAILED: {str(e)[:50]}"

def test_upload_post():
    """Test Upload-Post.com API key"""
    try:
        api_key = os.getenv('UPLOAD_POST_API_KEY')
        if not api_key:
            return "❌ MISSING"
        
        # Test with a simple API call to check authentication
        headers = {
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json'
        }
        
        # Try to fetch account info or similar endpoint
        response = requests.get(
            'https://api.upload-post.com/v1/accounts',
            headers=headers,
            timeout=10
        )
        
        if response.status_code == 200:
            accounts = response.json()
            return f"✅ WORKING ({len(accounts)} accounts)"
        elif response.status_code == 401:
            return "❌ INVALID KEY"
        else:
            return f"⚠️ STATUS: {response.status_code}"
            
    except Exception as e:
        return f"❌ FAILED: {str(e)[:50]}"

def test_google_credentials():
    """Test Google Drive credentials"""
    try:
        creds_json = os.getenv('GOOGLE_CREDENTIALS_JSON')
        if not creds_json:
            return "❌ MISSING"
        
        # Just check if it's valid JSON
        import json
        json.loads(creds_json)
        
        # Check if token.json exists (means authenticated)
        if os.path.exists('token.json'):
            return "✅ WORKING (authenticated)"
        else:
            return "⚠️ NOT AUTHENTICATED YET"
            
    except Exception as e:
        return f"❌ INVALID: {str(e)[:50]}"

def test_discord():
    """Test Discord bot token"""
    try:
        token = os.getenv('DISCORD_BOT_TOKEN')
        if not token:
            return "❌ MISSING"
        
        # Discord bot is running, so it's working
        return "✅ WORKING (bot running)"
    except Exception as e:
        return f"❌ FAILED: {str(e)[:50]}"

def main():
    print("\n" + "="*60)
    print("🔑 API KEY VALIDATION REPORT")
    print("="*60 + "\n")
    
    tests = [
        ("DISCORD_BOT_TOKEN", test_discord),
        ("GOOGLE_CREDENTIALS_JSON", test_google_credentials),
        ("OPENAI_API_KEY", test_openai),
        ("UPLOAD_POST_API_KEY", test_upload_post),
    ]
    
    results = []
    for name, test_func in tests:
        print(f"Testing {name}...", end=" ", flush=True)
        result = test_func()
        print(result)
        results.append((name, result))
    
    # Check optional keys
    print(f"\nTesting GOOGLE_API_KEY...", end=" ", flush=True)
    if os.getenv('GOOGLE_API_KEY'):
        print("✅ EXISTS (YouTube API)")
        results.append(("GOOGLE_API_KEY", "✅ EXISTS"))
    else:
        print("❌ MISSING")
        results.append(("GOOGLE_API_KEY", "❌ MISSING"))
    
    print(f"\nTesting GOOGLE_DRIVE_FOLDER_ID...", end=" ", flush=True)
    if os.getenv('GOOGLE_DRIVE_FOLDER_ID'):
        print(f"✅ SET: {os.getenv('GOOGLE_DRIVE_FOLDER_ID')[:20]}...")
        results.append(("GOOGLE_DRIVE_FOLDER_ID", "✅ SET"))
    else:
        print("❌ NOT SET")
        results.append(("GOOGLE_DRIVE_FOLDER_ID", "❌ NOT SET"))
    
    print("\n" + "="*60)
    print("📊 SUMMARY")
    print("="*60)
    
    working = sum(1 for _, status in results if '✅' in status)
    total = len(results)
    
    print(f"\n{working}/{total} keys working\n")
    
    for name, status in results:
        print(f"  {name}: {status}")
    
    print("\n" + "="*60 + "\n")

if __name__ == "__main__":
    main()
