"""APP_LINKS parsing: paths and http(s) only, ^ marks a new-tab entry."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from web.sysinfo import parse_app_links


def test_framed_and_new_tab_entries():
    apps = parse_app_links('Tesla=/tesla/, LAN=http://h:8480/, Globe= ^ http://h:4173/')
    assert apps == [
        {'name': 'Tesla', 'url': '/tesla/', 'new_tab': False},
        {'name': 'LAN', 'url': 'http://h:8480/', 'new_tab': False},
        {'name': 'Globe', 'url': 'http://h:4173/', 'new_tab': True},
    ]


def test_marker_does_not_let_bad_schemes_through():
    assert parse_app_links('X=^javascript:alert(1), Y=^, Z=^ftp://h/') == []


if __name__ == '__main__':
    test_framed_and_new_tab_entries(); test_marker_does_not_let_bad_schemes_through(); print('ok')
