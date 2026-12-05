import os
from pathlib import Path
import shutil
import stat
import subprocess


REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_SRC = REPO_ROOT / 'scripts' / 'quickstart.sh'
ENV_EXAMPLE_SRC = REPO_ROOT / '.env.example'


def _copy_sandbox(tmp_path: Path) -> Path:
    scripts_dir = tmp_path / 'scripts'
    scripts_dir.mkdir(parents=True, exist_ok=True)
    dst_script = scripts_dir / 'quickstart.sh'
    shutil.copy2(SCRIPT_SRC, dst_script)
    dst_script.chmod(0o755)
    shutil.copy2(ENV_EXAMPLE_SRC, tmp_path / '.env.example')
    return dst_script


def _parse_env(path: Path) -> dict[str, str]:
    values = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith('#') or '=' not in stripped:
            continue
        key, value = stripped.split('=', 1)
        values[key.strip()] = value
    return values


def test_quickstart_script_has_valid_bash_syntax_and_help():
    syntax = subprocess.run(['bash', '-n', str(SCRIPT_SRC)], capture_output=True, text=True)
    assert syntax.returncode == 0, syntax.stderr

    help_run = subprocess.run(['bash', str(SCRIPT_SRC), '--help'], capture_output=True, text=True)
    assert help_run.returncode == 0
    assert '--check' in help_run.stdout
    assert '--init-env-only' in help_run.stdout
    assert '--manual' in help_run.stdout
    assert '--model' in help_run.stdout


def test_quickstart_check_mode_never_writes_env(tmp_path):
    script = _copy_sandbox(tmp_path)
    result = subprocess.run(['bash', str(script), '--check', '--manual'], capture_output=True, text=True)
    assert not (tmp_path / '.env').exists()
    assert 'CrowdLens preflight check (mode: manual)' in result.stdout
    assert '.env does not exist yet' in result.stdout


def test_quickstart_init_env_docker_bootstraps_securely_and_preserves_existing(tmp_path):
    script = _copy_sandbox(tmp_path)
    first = subprocess.run(
        ['bash', str(script), '--init-env-only', '--model', 'qwen2.5:14b'],
        capture_output=True,
        text=True,
    )
    assert first.returncode == 0, first.stderr

    env_path = tmp_path / '.env'
    assert env_path.exists()
    assert stat.S_IMODE(env_path.stat().st_mode) == 0o600

    parsed = _parse_env(env_path)
    assert len(parsed['NEO4J_PASSWORD']) == 48
    assert parsed['NEO4J_PASSWORD'] not in first.stdout
    assert parsed['LLM_MODEL_NAME'] == 'qwen2.5:14b'
    assert parsed['LLM_BASE_URL'] == 'http://ollama:11434/v1'
    assert parsed['OPENAI_API_BASE_URL'] == 'http://ollama:11434/v1'
    assert parsed['EMBEDDING_BASE_URL'] == 'http://ollama:11434'
    assert parsed['NEO4J_URI'] == 'bolt://neo4j:7687'

    # Re-running must preserve existing credentials and settings verbatim.
    original_content = env_path.read_text(encoding='utf-8')
    second = subprocess.run(
        ['bash', str(script), '--init-env-only', '--model', 'llama3.1:8b'],
        capture_output=True,
        text=True,
    )
    assert second.returncode == 0, second.stderr
    assert env_path.read_text(encoding='utf-8') == original_content
    assert 'Preserving existing .env' in second.stdout


def test_quickstart_init_env_manual_fills_only_empty_password(tmp_path):
    script = _copy_sandbox(tmp_path)
    env_path = tmp_path / '.env'
    env_path.write_text('LLM_MODEL_NAME=custom-local:7b\nNEO4J_PASSWORD=\n', encoding='utf-8')

    run = subprocess.run(['bash', str(script), '--init-env-only', '--manual'], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr

    parsed = _parse_env(env_path)
    assert parsed['LLM_MODEL_NAME'] == 'custom-local:7b'
    assert len(parsed['NEO4J_PASSWORD']) == 48
    assert stat.S_IMODE(env_path.stat().st_mode) == 0o600


def test_quickstart_rejects_unsafe_model_name(tmp_path):
    script = _copy_sandbox(tmp_path)
    bad = subprocess.run(
        ['bash', str(script), '--init-env-only', '--model', 'qwen2.5; rm -rf /'],
        capture_output=True,
        text=True,
    )
    assert bad.returncode != 0
    assert 'Invalid model name' in bad.stderr
    assert not (tmp_path / '.env').exists()


def test_quickstart_check_strips_quotes_from_env_values(tmp_path):
    script = _copy_sandbox(tmp_path)
    (tmp_path / '.env').write_text(
        'LLM_DEFAULT_PROVIDER="ollama"\n'
        "LLM_MODEL_NAME='qwen2.5:14b'\n"
        'EMBEDDING_MODEL="nomic-embed-text"\n'
        'LLM_BASE_URL="http://localhost:11434/v1"\n'
        'NEO4J_PASSWORD="existing-secret-value"\n',
        encoding='utf-8',
    )
    result = subprocess.run(['bash', str(script), '--check'], capture_output=True, text=True)
    assert 'Configured provider=ollama, chat_model=qwen2.5:14b, embedding_model=nomic-embed-text' in result.stdout
    assert 'inside Docker Compose, use http://ollama:11434/v1' in result.stdout
    assert 'existing-secret-value' not in result.stdout
