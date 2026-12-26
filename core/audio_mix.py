"""Shared clip/track audio mix settings for preview and FFmpeg export."""
import math

def _number(value, default, low, high):
    try:
        v=float(value)
        if not math.isfinite(v):return float(default)
        return max(low,min(high,v))
    except (TypeError,ValueError,OverflowError):
        return float(default)

def _setting(item,key,default):
    # Canonical audio map takes precedence. Older projects may only have
    # some properties in style (or as top-level fields).
    for name in ("audio","style"):
        settings=item.get(name)
        if isinstance(settings,dict) and key in settings:
            return settings[key]
    return item.get(key,default)

def audio_settings(item):
    return {"volume":_number(_setting(item,"volume",100),100,0,200),
            "fade_in":_number(_setting(item,"fade_in",0),0,0,3600),
            "fade_out":_number(_setting(item,"fade_out",0),0,0,3600)}

def track_volume(track=None):
    if not track:return 100.
    # The track mixer writes an explicit top-level volume. Read older
    # nested track audio/style settings if no canonical value exists.
    value=track.get("volume",_setting(track,"volume",100))
    return _number(value,100,0,200)

def main_audio_track(project):
    return next((t for t in project.get("tracks",[]) if t.get("type")=="video"),None)

def clip_gain(item,track=None):
    return audio_settings(item)["volume"]*track_volume(track)/10000.

def fade_lengths(item,duration_seconds):
    settings=audio_settings(item)
    length=max(0.,float(duration_seconds))
    return min(length,settings["fade_in"]),min(length,settings["fade_out"])

def preview_gain(item,track,local_ms,duration_ms):
    """Same linear per-clip volume, track gain and clamped fades as export."""
    factor=clip_gain(item,track)
    fi,fo=fade_lengths(item,max(0.,duration_ms)/1000.)
    for span,elapsed in ((fi,local_ms/1000.),(fo,(duration_ms-local_ms)/1000.)):
        if span>0:factor*=max(0.,min(1.,elapsed/span))
    return factor
