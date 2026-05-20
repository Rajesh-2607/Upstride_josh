import os
import sys
import io

# Force UTF-8 on Windows so CrewAI's internal printer can handle non-ASCII chars (e.g. ₹)
if sys.stdout.encoding != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
if sys.stderr.encoding != "utf-8":
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
os.environ["PYTHONIOENCODING"] = "utf-8"
os.environ["PYTHONUTF8"] = "1"
import uvicorn
import webbrowser
import threading
import time
from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.responses import FileResponse, PlainTextResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from typing import Optional
from dotenv import load_dotenv

load_dotenv()

from crew_manager import CrewManager

app = FastAPI(
    title="Transaction Irregularity Detection API",
    description="AI-powered bank transaction fraud & anomaly detection using CrewAI agents",
    version="2.0.0"
)

manager = CrewManager()

static_dir = os.path.join(os.path.dirname(__file__), "static")
if not os.path.exists(static_dir):
    os.makedirs(static_dir)

# =========================================================================
# SCHEMAS
# =========================================================================

class RunAnalysisRequest(BaseModel):
    mode: str = Field("live", description="'live' or 'simulation'")

# =========================================================================
# ENDPOINTS
# =========================================================================

@app.post("/api/run-analysis")
async def run_analysis(req: RunAnalysisRequest):
    """Start a new Irregularity Detection crew run."""
    api_keys = {
        "OPENAI_API_KEY": os.environ.get("OPENAI_API_KEY", ""),
        "GEMINI_API_KEY": os.environ.get("GEMINI_API_KEY", ""),
        "LLM_MODEL": os.environ.get("LLM_MODEL", "gpt-4o-mini")
    }
    inputs = {"mode": req.mode}
    try:
        run_id = manager.start_run(inputs, api_keys)
        return {"run_id": run_id, "status": "started"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to start analysis: {str(e)}")

@app.get("/api/run-status/{run_id}")
async def get_run_status(run_id: str):
    """Retrieve status and logs for an active or completed run."""
    run_state = manager.get_run_status(run_id)
    if run_state["status"] == "not_found":
        raise HTTPException(status_code=404, detail="Run ID not found.")
    return run_state

@app.get("/api/download-report/{run_id}")
async def download_report(run_id: str):
    """Download the final alert report as a markdown file."""
    run_state = manager.get_run_status(run_id)
    if run_state["status"] == "not_found":
        raise HTTPException(status_code=404, detail="Run ID not found.")
    if not run_state["result"]:
        raise HTTPException(status_code=400, detail="Report is not ready yet.")
    return PlainTextResponse(
        content=run_state["result"],
        headers={"Content-Disposition": f"attachment; filename=irregularity_report_{run_id}.md"}
    )

@app.post("/api/upload-transactions")
async def upload_transactions(file: UploadFile = File(...)):
    """Accept and save a JSON transactions file for analysis."""
    if not file.filename.endswith(".json"):
        raise HTTPException(status_code=400, detail="Only .json files are accepted.")
    try:
        import json
        contents = await file.read()
        parsed = json.loads(contents)
        if not isinstance(parsed, list):
            raise HTTPException(status_code=400, detail="JSON must be an array of transaction objects.")
        tx_path = os.path.join(static_dir, "transactions.json")
        with open(tx_path, "wb") as f:
            f.write(contents)
        return JSONResponse({"success": True, "message": f"Uploaded {len(parsed)} transactions.", "count": len(parsed)})
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON format.")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Upload failed: {str(e)}")

# =========================================================================
# STATIC SERVING
# =========================================================================

@app.get("/")
async def root():
    return FileResponse(os.path.join(static_dir, "index.html"))

app.mount("/static", StaticFiles(directory=static_dir), name="static")

# =========================================================================
# SERVER ENTRY
# =========================================================================

def open_browser():
    time.sleep(1.5)
    webbrowser.open("http://127.0.0.1:8000")

if __name__ == "__main__":
    print("\n" + "="*60)
    print("  TRANSACTION IRREGULARITY DETECTION — LAUNCHING...")
    print("  URL: http://127.0.0.1:8000")
    print("="*60 + "\n")
    threading.Thread(target=open_browser, daemon=True).start()
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
