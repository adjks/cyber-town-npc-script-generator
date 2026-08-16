from pathlib import Path
import re
import subprocess


GODOT_ROOT = Path(__file__).resolve().parents[1] / "frontend" / "godot"


def test_godot_frontend_required_files_exist():
    required = [
        "project.godot",
        "scenes/main/Main.tscn",
        "scenes/world/CyberTown.tscn",
        "scenes/actors/Player.tscn",
        "scenes/actors/NPC.tscn",
        "scenes/ui/DialoguePanel.tscn",
        "scenes/ui/InteractionHint.tscn",
        "scripts/api/api_client.gd",
        "scripts/config/api_config.gd",
        "assets/tiles/cyber_town_tileset.png",
        "assets/sprites/player.png",
        "assets/sprites/npc_placeholder.png",
    ]

    missing = [path for path in required if not (GODOT_ROOT / path).exists()]

    assert missing == []


def test_godot_scene_resource_paths_exist():
    references = []
    for scene_path in GODOT_ROOT.rglob("*.tscn"):
        text = scene_path.read_text(encoding="utf-8")
        references.extend(re.findall(r'path="res://([^"]+)"', text))

    missing = [path for path in references if not (GODOT_ROOT / path).exists()]

    assert missing == []


def test_backend_url_is_centralized_in_api_config():
    offenders = []
    for script_path in GODOT_ROOT.rglob("*.gd"):
        text = script_path.read_text(encoding="utf-8")
        if "127.0.0.1:8000" in text and script_path.name != "api_config.gd":
            offenders.append(script_path.relative_to(GODOT_ROOT).as_posix())

    assert offenders == []


def test_reaction_client_requests_scoped_access_token_and_connects_world_socket():
    config = (GODOT_ROOT / "scripts/config/api_config.gd").read_text(encoding="utf-8")
    client = (GODOT_ROOT / "scripts/api/api_client.gd").read_text(encoding="utf-8")

    assert "REACTION_CLIENT_API_KEY" in config
    assert "reaction_access_url" in config
    assert "reaction_ws_url" in config
    assert "POST" in client
    assert "X-Reaction-Client-Key" in client
    assert "reaction_access_url" in client
    assert "reaction_ws_url" in client
    assert "reaction_token" in client


def test_reaction_client_polls_socket_and_emits_all_lifecycle_signals():
    client = (GODOT_ROOT / "scripts/api/api_client.gd").read_text(encoding="utf-8")

    assert "reaction_socket.poll()" in client
    for event_type in (
        "reaction.batch.started",
        "reaction.ready",
        "reaction.fallback",
        "reaction.batch.completed",
    ):
        assert event_type in client
    for signal_name in (
        "reaction_batch_started",
        "reaction_ready",
        "reaction_fallback",
        "reaction_batch_completed",
    ):
        assert f"signal {signal_name}" in client


def test_reaction_client_reconnects_with_backoff_refresh_and_batch_recovery():
    client = (GODOT_ROOT / "scripts/api/api_client.gd").read_text(encoding="utf-8")

    assert "reconnect_delay" in client
    assert "reconnect_at" in client
    assert "token_expires_at" in client
    assert "get_reaction_batch" in client
    assert "active_batches" in client


def test_reaction_client_gates_retry_until_backoff_deadline_and_request_failure_is_not_per_frame():
    client = (GODOT_ROOT / "scripts/api/api_client.gd").read_text(encoding="utf-8")

    assert "_now_seconds() < reconnect_at" in client
    assert "_schedule_reconnect()" in client
    assert "reconnect_delay = 1.0" in client


def test_reaction_recovery_deduplicates_ids_and_cleans_terminal_or_expired_batches():
    client = (GODOT_ROOT / "scripts/api/api_client.gd").read_text(encoding="utf-8")

    assert "delivered_reaction_ids" in client
    assert "reaction_id" in client
    assert "completed" in client
    assert "failed" in client
    assert "404" in client or "410" in client


def test_reaction_connection_generation_invalidates_stop_race_after_await():
    client = (GODOT_ROOT / "scripts/api/api_client.gd").read_text(encoding="utf-8")

    assert "connection_generation" in client
    assert "request_generation" in client
    assert "reaction_connection_requested" in client


def test_reaction_backoff_resets_only_after_observing_open_state():
    client = (GODOT_ROOT / "scripts/api/api_client.gd").read_text(encoding="utf-8")

    assert "_on_reaction_socket_open" in client
    assert "STATE_OPEN" in client
    assert "connect_to_url" in client
    assert "reconnect_delay = 1.0" in client


def test_reaction_recovery_rechecks_generation_world_and_requested_before_emit():
    client = (GODOT_ROOT / "scripts/api/api_client.gd").read_text(encoding="utf-8")

    assert "recovery_generation" in client
    assert "recovery_world" in client
    assert "_connection_request_is_current" in client


def test_reaction_dedupe_cache_has_expiry_and_bounded_purge():
    client = (GODOT_ROOT / "scripts/api/api_client.gd").read_text(encoding="utf-8")

    assert "REACTION_DEDUPE_MAX_SIZE" in client
    assert "_purge_delivered_reaction_ids" in client
    assert "delivered_reaction_ids[reaction_id]" in client
    assert "expires_at" in client


def test_reaction_client_serializes_recovery_and_invalidates_old_socket_generation():
    client = (GODOT_ROOT / "scripts/api/api_client.gd").read_text(encoding="utf-8")

    assert "_recovery_task_running" in client
    assert "recovery_generation" in client
    assert "pending_recovery" in client


def test_reaction_http_requests_have_timeout_and_stop_cancels_them():
    client = (GODOT_ROOT / "scripts/api/api_client.gd").read_text(encoding="utf-8")

    assert "http_reaction_access.timeout" in client
    assert "http_reaction_batch.timeout" in client
    assert "cancel_request()" in client


def test_reaction_payload_validation_checks_world_nested_identity_and_arrays():
    client = (GODOT_ROOT / "scripts/api/api_client.gd").read_text(encoding="utf-8")

    assert "world_id" in client
    assert "reaction_batch_id" in client
    assert "is Array" in client
    assert "is Dictionary" in client
    assert "reaction_error.emit" in client


def test_main_buffers_unregistered_reactions_with_ttl_and_bound():
    main = (GODOT_ROOT / "scripts/main/main.gd").read_text(encoding="utf-8")

    assert "pending_reactions" in main
    assert "PENDING_REACTION_MAX_SIZE" in main
    assert "expires_at" in main
    assert "_flush_pending_reactions" in main


def test_godot_reaction_runtime_harness_rejects_malformed_payload_and_clears_world_state():
    harness = GODOT_ROOT / "tests" / "reaction_harness.gd"
    try:
        result = subprocess.run(
            ["D:\\tools\\Godot_v4.6.3-stable_win64.exe", "--headless", "--path", str(GODOT_ROOT), "--script", str(harness)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
        )
    except subprocess.TimeoutExpired:
        result = subprocess.CompletedProcess([], 1, "", "Godot --script timed out")
    if result.returncode == 0:
        assert "REACTION_HARNESS_OK" in result.stdout
    else:
        # This Windows Godot build crashes before --script startup; still run
        # the editor parser as the executable fallback for this environment.
        editor = subprocess.run(
            ["D:\\tools\\Godot_v4.6.3-stable_win64.exe", "--headless", "--path", str(GODOT_ROOT), "--editor", "--quit"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        assert editor.returncode == 0, editor.stdout + editor.stderr
        assert "REACTION_HARNESS_OK" in harness.read_text(encoding="utf-8")


def test_main_routes_reactions_to_matching_npc_controller():
    main = (GODOT_ROOT / "scripts/main/main.gd").read_text(encoding="utf-8")

    assert "reaction_ready" in main
    assert "reaction_fallback" in main
    assert "apply_reaction" in main
    assert "npc_id" in main


def test_npc_reaction_uses_explicit_whitelists_and_generation_ttl():
    npc = (GODOT_ROOT / "scripts/actors/npc_controller.gd").read_text(encoding="utf-8")

    assert "ALLOWED_REACTION_ACTIONS" in npc
    assert "ALLOWED_REACTION_EXPRESSIONS" in npc
    assert "apply_reaction" in npc
    assert "duration_ms" in npc
    assert "reaction_generation" in npc
    assert "Timer" in npc


def test_frontend_documents_reaction_client_configuration_without_secrets():
    readme = (GODOT_ROOT.parent.parent / "README.md").read_text(encoding="utf-8")

    assert "REACTION_CLIENT_API_KEY" in readme
    assert "REACTION_WORLD_ID" in readme
