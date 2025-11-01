WEATHER APP

Full-stack weather app using FastAPI backend and Chart.js frontend. Fetches 5-day/3-hour forecast from OpenWeather and renders interactive temperature charts.

Tech
*Backend: Python, FastAPI, Uvicorn, Requests
*Frontend: HTML/CSS/JS, Chart.js

Run
```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export OPENWEATHER_API_KEY=your_key_here   # or set in backend/.env
uvicorn main:app --reload --port 8001
