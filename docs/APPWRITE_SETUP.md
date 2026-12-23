# Appwrite setup

Project: use the existing **parsa_startup** project (ID: `6b2966d5002086fe172a`, Frankfurt region). Do not use the ClassShare project.

Create a database with ID `besaaz` and these TablesDB tables. Add the columns below; make IDs match the environment file.

## ideas
- title: varchar(120), required
- summary: text, required
- description: mediumtext, required
- category: varchar(80), required
- stage: varchar(80), required
- looking_for: text, optional
- owner_id: varchar(64), required
- owner_name: varchar(120), required
- status: varchar(24), required (pending/approved/rejected)

## collaboration_requests
- idea_id: varchar(64), required
- user_id: varchar(64), required
- user_name: varchar(120), required
- message: text, required
- status: varchar(24), required

## profiles (next iteration)
- display_name: varchar(120), required
- bio: text, optional
- roles: varchar(255), required

Create a Storage bucket with ID `besaaz-files` for future project attachments. Keep file access private by default. Configure Appwrite Auth email/password and Google OAuth redirect URLs after the production domain is known.

## Vercel environment variables
Set every key in `.env.example` in Vercel Project Settings → Environment Variables. Generate a unique long `FLASK_SECRET_KEY`; never reuse the example value. Add the Appwrite API key only as a server-side environment variable. Do not expose it with a `NEXT_PUBLIC_` or client-side variable.

## Publication moderation
New ideas are created with `status=pending`. Only rows with `status=approved` appear in public discovery. Add an admin moderation workflow before accepting public submissions at scale.
