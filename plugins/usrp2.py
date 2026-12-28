"""Second AllStar node (node 683971, on the display Pi).

The AllStar plugin (plugins/usrp.py) reads its node from a config section;
this file only names the second one, because the loader takes one plugin per
file. Its config is the USRP2_* section, its routing source/sink is
'usrp2' / 'usrp2_tx', its panel /usrp2, its state files usrp2_*.json.

Enable with:
    ENABLE_USRP2 = True
    USRP2_REMOTE_HOST = 192.168.2.139   # the node's IP
    USRP2_REMOTE_PORT = 32002           # ASL on the node listens here
    USRP2_LISTEN_PORT = 34002           # gateway listens here
    USRP2_NODE = 683971
    USRP2_AMI_HOST = 192.168.2.139
    USRP2_AMI_PORT = 5038
    USRP2_AMI_USER = gateway
    USRP2_AMI_SECRET = <secret>
"""
import os
import sys

# Import usrp.py the way the loader does (plugins.usrp), so there is one
# copy of the module. Run on its own from plugins/, fall back to the path.
try:
    from plugins.usrp import UsrpPlugin
except ImportError:
    _here = os.path.dirname(os.path.abspath(__file__))
    if _here not in sys.path:
        sys.path.insert(0, _here)
    from usrp import UsrpPlugin  # noqa: E402


class Usrp2Plugin(UsrpPlugin):
    PLUGIN_ID = 'usrp2'
    PLUGIN_NAME = 'AllStar 2 (USRP)'
    CONFIG_PREFIX = 'USRP2'


PLUGIN_CLASS = Usrp2Plugin
