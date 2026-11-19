import json
import sys

from runlib import config


def test_experiment_cpph_config_matches_harness_default():
    sys.path.insert(0, str(config.REPO_ROOT / "harness"))
    from cpph.model import DEFAULT_CONFIG
    assert json.loads(config.CPPH_INIT_CONFIG.read_text()) == DEFAULT_CONFIG
