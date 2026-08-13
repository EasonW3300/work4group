"""Run the same-origin FastAPI application for local development."""

import uvicorn

# uvicorn serves the API, generated assets, and current static frontend on one local origin.

if __name__ == "__main__":
    uvicorn.run("backend.api:app", host="127.0.0.1", port=8000, reload=False)
