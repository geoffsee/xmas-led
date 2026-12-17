"""Audio source descriptions.

Internet radio, a local file, a future FM receiver, and any other live PCM
reader share one job: publish features, and publish a recording position only
when the source actually has one. An iHeart stream is not the terrestrial
broadcast and is not a recording clock by itself.
"""

from __future__ import annotations

BREEZE = {
    "name": "105.3 The Breeze",
    "call_sign": "WNOH-FM",
    "iheart_id": "4900",
    "site": "https://1053thebreeze.iheart.com/",
    "recent": "https://1053thebreeze.iheart.com/music/recently-played/",
    # Station API streams.secure_shoutcast_stream. Continuous audio/aac.
    # ffmpeg follows the 302 to cloud.revma.ihrhls.com. Verified 2026-12-16.
    "stream": "https://stream.revma.ihrhls.com/zc4900",
    "streams": {
        "secure_shoutcast": "https://stream.revma.ihrhls.com/zc4900",
        "shoutcast": "http://stream.revma.ihrhls.com/zc4900",
        "secure_hls": "https://stream.revma.ihrhls.com/zc4900/hls.m3u8",
        "hls": "http://stream.revma.ihrhls.com/zc4900/hls.m3u8",
    },
}


def ffmpeg_executable() -> str:
    """Prefer the imageio-ffmpeg wheel. Fall back to ffmpeg on PATH."""
    try:
        import imageio_ffmpeg
    except ImportError:
        return "ffmpeg"
    try:
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def ffmpeg_pcm_command(source: str, sample_rate: int = 22050) -> list[str]:
    """Decode ``source`` to mono signed 16-bit PCM on stdout.

    ``source`` may be a file path or a stream URL. The caller owns the process
    and must not run this inside the Art-Net loop. HTTP sources send the same
    user agent and referer the iHeart player uses.
    """
    command = [
        ffmpeg_executable(),
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
    ]
    if source.startswith(("http://", "https://")):
        command.extend(
            [
                "-user_agent",
                "Mozilla/5.0",
                "-referer",
                "https://www.iheart.com/",
            ]
        )
    command.extend(
        [
            "-i",
            source,
            "-ac",
            "1",
            "-ar",
            str(sample_rate),
            "-f",
            "s16le",
            "-acodec",
            "pcm_s16le",
            "pipe:1",
        ]
    )
    return command
