"""Contract checks for deploy/docker/config/datakit/eltdx.yaml (T05).

The document ships inside the config bind mount, so the baseline datakit also sees
it: it must stay disabled and must only use keys frozen in the interface contract.
"""

from __future__ import annotations

import pytest
import yaml

from eltdx_support import (
    ELTDX_DOCUMENT,
    clean_env,  # noqa: F401 - autouse fixture
    load_eltdx_config_module,
)

#: Frozen key set from docs/plans/eltdx-interface-contract.md section 10.
CONTRACT_KEYS = {
    "parser_id",
    "enabled",
    "codes",
    "timeout",
    "pool_size",
    "lot_size",
    "sec_type",
    "allow_bj",
    "allow_convertible_bond",
    "reconnect_backoff_initial",
    "reconnect_backoff_max",
    "reconnect_max_attempts",
    "subscribe_debounce_ms",
    "data_root",
    "extras",
}


@pytest.fixture()
def module(monkeypatch):
    return load_eltdx_config_module(monkeypatch)


def test_document_uses_only_frozen_keys():
    document = yaml.safe_load(ELTDX_DOCUMENT.read_text(encoding="utf-8"))
    assert set(document) <= CONTRACT_KEYS, sorted(set(document) - CONTRACT_KEYS)


def test_shipped_document_loads_disabled(module):
    config = module.load_parser_config(ELTDX_DOCUMENT)
    assert config.enabled is False
    assert config.parser_id == "eltdx"
    assert config.codes == ()
    assert config.pool_size == 2
    assert config.sec_type == "stock"
    assert config.data_root == "/var/lib/wtpy/storage/eltdx"
    assert config.allow_bj is False
    assert config.allow_convertible_bond is False


def test_disabled_config_must_not_build_a_parser(module):
    config = module.load_parser_config(ELTDX_DOCUMENT)

    with pytest.raises(module.EltdxConfigError):
        module.build_from_config(lambda *args, **kwargs: pytest.fail("built a parser"), config)


def test_enabled_document_parses_with_market_qualified_codes(module, tmp_path):
    path = tmp_path / "eltdx.yaml"
    path.write_text(
        "parser_id: eltdx\nenabled: true\ncodes:\n  - SSE.600000\n  - sh600001\n",
        encoding="utf-8",
    )
    config = module.load_parser_config(path)
    assert config.enabled is True
    assert config.codes == ("SSE.600000", "SSE.600001")
    assert set(config.parser_kwargs()) == {
        "codes",
        "timeout",
        "pool_size",
        "lot_size",
        "sec_type",
        "allow_bj",
        "allow_convertible_bond",
        "config",
    }


@pytest.mark.parametrize(
    "text",
    [
        "parser_id: eltdx\npool_size: 0\n",
        "parser_id: eltdx\ncodes:\n  - \"600000\"\n",
        "parser_id: other\nenabled: false\n",
        "parser_id: eltdx\nenabled: false\nsec_type: fund\n",
    ],
)
def test_invalid_documents_are_rejected(module, tmp_path, text):
    path = tmp_path / "broken.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(module.EltdxConfigError):
        module.load_parser_config(path)
