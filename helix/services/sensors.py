# services/sensors.py

from services.config import USE_REAL_HARDWARE
from services.sensor_daemon import get_sensor_status, start_sensor_daemon


def read_temperature_sensor():
    """
    Reads room temperature and humidity from the background sensor daemon.
    """
    start_sensor_daemon()
    status = get_sensor_status()

    if status.get("success") and status.get("temperature") is not None:
        return {
            "mode": status.get("mode") or "Unknown",
            "temperature": status["temperature"],
            "humidity": status["humidity"],
        }

    if status.get("error"):
        return {"error": status["error"]}

    if not USE_REAL_HARDWARE:
        return {
            "mode": "Simulation",
            "temperature": 24,
            "humidity": 55,
        }

    return {"error": "Waiting for sensor reading..."}
