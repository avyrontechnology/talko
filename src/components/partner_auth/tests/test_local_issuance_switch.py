from src.core.environment import TalkoENV


def test_local_issuance_defaults_to_on_so_nothing_changes_until_flipped():
    assert TalkoENV.LOCAL_KEY_ISSUANCE is True


def test_env_parsing_only_false_disables(monkeypatch):
    import importlib

    import src.core.environment as env

    monkeypatch.setenv("LOCAL_KEY_ISSUANCE", "false")
    assert importlib.reload(env).TalkoENV.LOCAL_KEY_ISSUANCE is False
    monkeypatch.setenv("LOCAL_KEY_ISSUANCE", "anything")
    assert importlib.reload(env).TalkoENV.LOCAL_KEY_ISSUANCE is True
    monkeypatch.delenv("LOCAL_KEY_ISSUANCE")
    importlib.reload(env)
