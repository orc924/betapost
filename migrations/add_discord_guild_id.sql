-- Migration: Add discord_guild_id to accounts table for multi-server isolation
-- Author: Auto-generated
-- Date: 2025-11-16

-- Step 1: Add discord_guild_id column (nullable for migration period)
ALTER TABLE accounts 
ADD COLUMN IF NOT EXISTS discord_guild_id TEXT;

-- Step 2: Create index for performance
CREATE INDEX IF NOT EXISTS idx_accounts_discord_guild_id 
ON accounts(discord_guild_id);

-- Step 3: Drop old global username unique constraint
ALTER TABLE accounts 
DROP CONSTRAINT IF EXISTS accounts_username_key;

-- Step 4: Add composite unique constraint (guild_id + username)
ALTER TABLE accounts 
ADD CONSTRAINT unique_guild_username UNIQUE (discord_guild_id, username);

-- Step 5: Add partial unique index for legacy accounts (discord_guild_id IS NULL)
-- This prevents duplicate usernames in legacy "global" mode during migration
CREATE UNIQUE INDEX IF NOT EXISTS unique_username_legacy 
ON accounts(username) 
WHERE discord_guild_id IS NULL;

-- Note: Existing accounts will have discord_guild_id = NULL
-- They will work in ALL servers until assigned to a specific guild
-- Use /assign_guild command to assign accounts to specific Discord servers

-- To backfill existing accounts to a specific guild, run:
-- UPDATE accounts SET discord_guild_id = 'YOUR_DISCORD_GUILD_ID' WHERE discord_guild_id IS NULL;
