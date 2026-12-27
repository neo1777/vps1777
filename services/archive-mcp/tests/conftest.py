"""Le prove importano onnxruntime anche da sole: qui la sua telemetria si spegne prima che possa partire (27/12/2026)."""
import os

os.environ["ORT_DISABLE_TELEMETRY"] = "1"
