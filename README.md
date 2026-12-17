# ALPHA BOT — Quantitative Intelligence

ALPHA BOT is a quantitative market research and intelligence platform focused on Deriv Synthetic Indices, beginning with Volatility 50 (R_50).

## Architecture

- Frontend: React, TypeScript and Vite
- Backend: Python and FastAPI
- Market data: Deriv public WebSocket feed
- Database: SQLite
- Charts: Recharts
- Frontend hosting: Vercel
- Backend hosting: Render

## Features

- Live market feed and market history
- Multi-timeframe market analysis
- Research-based trading opportunities and signals
- Strategy workspace
- Risk management interface
- Trade and signal history
- Market performance and analysis views

## Local development

### Frontend

Install dependencies:

    npm install

Start the frontend:

    npm run dev

### Backend

Create and activate a Python virtual environment, then install dependencies:

    python3 -m venv backend/venv
    source backend/venv/bin/activate
    pip install -r requirements.txt

Start the API from the project root:

    uvicorn main:app --app-dir backend --reload --host 127.0.0.1 --port 8000

The Vite development server proxies API requests to the local backend.

## Production deployment

### Backend — Render

Build command:

    pip install -r requirements.txt

Start command:

    uvicorn main:app --app-dir backend --host 0.0.0.0 --port $PORT

Configure these environment variables:

- DB_PATH: /var/data/v50_quant.db
- FRONTEND_URL: Your deployed Vercel frontend URL

Attach a persistent disk mounted at /var/data to retain SQLite data across service restarts.

### Frontend — Vercel

Build command:

    npm run build

Output directory:

    dist

Configure this environment variable:

- VITE_API_BASE_URL: Your deployed Render backend URL

## Research and risk disclaimer

ALPHA BOT provides experimental quantitative research and market intelligence. Its signals and confidence values are not guaranteed predictions and should not be treated as financial advice.

Market-price observations are not confirmed broker executions or realised profit and loss. Actual execution prices, spreads and slippage may differ.

Automated execution must not be assumed to be enabled. Validate strategies through historical testing and demo trading before considering any live use.
