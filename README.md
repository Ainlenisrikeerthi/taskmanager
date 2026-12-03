# TaskFlow

TaskFlow is a task assignment and tracking platform with a Django REST API and a React/Vite frontend. The frontend and its UI remain unchanged.

## Project layout

- `taskflow-backend/` — Django REST API (Python 3.10+)
- `taskflow-frontend/` — React + Vite

## Run locally

1. Copy `taskflow-backend/.env.example` to `taskflow-backend/.env`. The default blank `DB_URL` uses local SQLite. Set a long random `JWT_SECRET`.
2. From `taskflow-backend`, install dependencies and initialize the database:

   ```powershell
   python -m pip install -r requirements.txt
   python manage.py migrate
   python manage.py runserver 0.0.0.0:8080
   ```

3. In `taskflow-frontend`, install packages and start Vite:

   ```powershell
   npm install
   npm run dev
   ```

The API remains on `http://localhost:8080/api`, matching the existing frontend configuration. The UI source and styles were not changed.

If Django reports `failed to resolve host 'your-host'`, your `.env` still contains the example PostgreSQL URL. Leave `DB_URL` blank for local SQLite, or replace it with your real PostgreSQL/Supabase connection URL.

## Existing PostgreSQL database

Set `DB_URL` to the PostgreSQL connection URL and back up the database first. For a database initialized with `taskflow-backend/supabase_schema.sql`, mark its existing tables as the initial Django migration with `python manage.py migrate --fake-initial`. For an empty database, use `python manage.py migrate` to create the schema.

## Features

The Django API implements authentication, task and assignment management, admin dashboards, profiles, comments, and notifications. It accepts the existing bearer JWT format and keeps the existing `/api/...` endpoints.

Coding challenge records and test cases are stored by Django. Code generation and running/submitting code require a separately isolated code execution service; these endpoints return HTTP 503 until one is configured. Submitted code is not executed inside the Django web process.

## Tech stack

| Layer | Technology |
|---|---|
| Frontend | React, Vite, React Router |
| Backend | Django, Django REST Framework |
| Database | SQLite locally; PostgreSQL/Supabase via `DB_URL` |
| Authentication | HS256 bearer JWT |
