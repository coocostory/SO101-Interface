"""Optional secondary camera choices for Space Live."""
import camera

BINARY = camera.BINARY


async def devices() -> list[dict[str, str]]:
    wrist = camera.wrist_uid()
    return [device for device in await camera.devices() if device["id"] != wrist]
