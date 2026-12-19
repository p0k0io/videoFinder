#FastAPI imports
from fastapi import Body, FastAPI, File, UploadFile

import base64


app = FastAPI()
 

@app.post("/api/process")
async def process_data(video: UploadFile = File(...)):

    # Leer el video
    content = await video.read()

    with open(f"recibidos/{video.filename}", "wb") as f:
        f.write(content)

    base64_video = base64.b64encode(content).decode('utf-8')

    return {
        "message": "Data processed successfully",
        "filename": video.filename,
        "base64": base64_video
    }