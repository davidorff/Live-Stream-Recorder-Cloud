"""Lossless, default-only compaction for selected high-volume HLS diagnostics.

This module changes only the text written to the diagnostic log. It does not
change browser observation, event delivery, recording, payload capture or UI
progress cadence. A value is omitted only when it exactly matches the
session-level V348 schema defaults.
"""

_WORKER_DEFAULTS = {
    "worker_type": "dedicated",
    "worker_mode": "classic",
    "reason": "none",
    "error_name": "none",
    "extractable": "False",
    "source_modified": "False",
    "worker_arguments_changed": "True",
    "worker_options_forwarded_unchanged": "True",
    "worker_url_replaced": "True",
    "worker_location_semantics_changed": "True",
    "key_material_inspected": "False",
    "key_bytes_logged": "False",
    "key_bytes_transferred": "False",
    "request_response_body_logged": "False",
    "cdp_used": "False",
}

_MSE_DEFAULTS = {
    "source_id": "1",
    "updating": "False",
    "mode": "segments",
    "timestamp_offset_s": "0.000",
    "append_window_start_s": "0.000",
    "append_window_end_s": "-1.000",
    "error_name": "none",
    "payload_read": "False",
    "payload_copied": "False",
    "payload_logged": "False",
    "request_response_body_logged": "False",
    "key_bytes_logged": "False",
    "cdp_used": "False",
}

_SCHEMA_LINE = (
    "schema=1; applies_to=HLS_BLOB_WORKER_WEBCRYPTO_V336,HLS_MSE_APPEND_METADATA_V337,YTDLP_PROGRESS,SPEED_SAMPLE; "
    "omit_only_on_exact_default=True; "
    "worker_defaults=worker_type:dedicated,worker_mode:classic,reason:none,error_name:none,"
    "extractable:False,source_modified:False,worker_arguments_changed:True,"
    "worker_options_forwarded_unchanged:True,worker_url_replaced:True,"
    "worker_location_semantics_changed:True,key_material_inspected:False,key_bytes_logged:False,"
    "key_bytes_transferred:False,request_response_body_logged:False,cdp_used:False; "
    "mse_defaults=source_id:1,updating:False,mode:segments,timestamp_offset_s:0.000,"
    "append_window_start_s:0.000,append_window_end_s:-1.000,error_name:none,payload_read:False,"
    "payload_copied:False,payload_logged:False,request_response_body_logged:False,"
    "key_bytes_logged:False,cdp_used:False; "
    "ytdlp_progress_defaults=displayed_bytes:staged_bytes_if_equal,aggregate_bytes:staged_bytes_if_equal,"
    "fragment_bytes:0,final_media_bytes:0,phase:downloading; "
    "speed_sample_defaults=mode:hls_vod_mp4; "
    "nondefault_values_retained=True; event_generation_and_capture_cadence_unchanged=True"
)


def diagnostic_compaction_schema_v348():
    """Return the one-per-process log legend for V348's omitted defaults."""
    return _SCHEMA_LINE


def compact_hls_diag_detail_v348(event, detail):
    """Omit only repeated exact defaults from three verbose event families.

    All non-default values, identifiers, timestamps, byte counts, sequence
    numbers, status transitions, and error details remain present and retain
    their original field names. Unknown event families are returned unchanged.
    """
    event = str(event or "")
    if event not in {
        "HLS_BLOB_WORKER_WEBCRYPTO_V336",
        "HLS_MSE_APPEND_METADATA_V337",
        "YTDLP_PROGRESS",
        "SPEED_SAMPLE",
    }:
        return detail

    text = str(detail or "")
    tokens = text.split("; ")
    fields = {}
    for token in tokens:
        if "=" in token:
            key, value = token.split("=", 1)
            fields[key] = value

    defaults = {}
    if event == "HLS_BLOB_WORKER_WEBCRYPTO_V336":
        defaults.update(_WORKER_DEFAULTS)
    elif event == "HLS_MSE_APPEND_METADATA_V337":
        defaults.update(_MSE_DEFAULTS)
    elif event == "SPEED_SAMPLE":
        defaults["mode"] = "hls_vod_mp4"
    else:
        staged = fields.get("staged_bytes")
        if staged is not None and fields.get("displayed_bytes") == staged:
            defaults["displayed_bytes"] = staged
        if staged is not None and fields.get("aggregate_bytes") == staged:
            defaults["aggregate_bytes"] = staged
        defaults.update({
            "fragment_bytes": "0",
            "final_media_bytes": "0",
            "phase": "downloading",
        })

    compacted = []
    for token in tokens:
        if "=" not in token:
            compacted.append(token)
            continue
        key, value = token.split("=", 1)
        if defaults.get(key) == value:
            continue
        compacted.append(token)
    return "; ".join(compacted)
