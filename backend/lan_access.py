# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Opt-in IPv4 sharing on the Mac's current Wi-Fi subnet."""
import base64
import hmac
import ipaddress
import os
import re
import secrets
import subprocess

PRIVATE_NETWORKS = tuple(map(ipaddress.IPv4Network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))
USERNAME = 'vector'


def wifi_network():
    try:
        ports = subprocess.check_output(
            ['/usr/sbin/networksetup', '-listallhardwareports'], text=True, timeout=4)
        match = re.search(r'^Hardware Port: (?:Wi-Fi|AirPort)\nDevice: (\w+)$', ports, re.M)
        if not match:
            raise ValueError('未找到 Wi-Fi 网卡')
        info = subprocess.check_output(['/sbin/ifconfig', match[1]], text=True, timeout=4)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError('无法读取 Wi-Fi 网卡') from exc
    for addr, mask in re.findall(r'^\s+inet ([\d.]+) netmask (0x[0-9a-fA-F]+)', info, re.M):
        netmask = ipaddress.IPv4Address(int(mask, 16))
        network = ipaddress.IPv4Interface(f'{addr}/{netmask}')
        if any(network.network.subnet_of(private) for private in PRIVATE_NETWORKS):
            return network
    raise ValueError('Wi-Fi 未获得受支持的私网 IPv4 地址')


def load_key(path):
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        if path.is_symlink() or not path.is_file():
            raise ValueError('访问口令必须是本地普通文件')
        path.chmod(0o600)
    else:
        with os.fdopen(descriptor, 'w', encoding='ascii') as stream:
            stream.write(secrets.token_urlsafe(18)+'\n')
    key = path.read_text(encoding='ascii').strip()
    if not re.fullmatch(r'[A-Za-z0-9_-]{24,64}', key):
        raise ValueError(f'访问口令格式无效：{path}')
    return key


class WifiAccess:
    def __init__(self, interface, port, key):
        self.network = interface.network
        self.host = f'{interface.ip}:{port}'
        self.url = 'http://' + self.host
        self.token = base64.b64encode(f'{USERNAME}:{key}'.encode('ascii'))

    def accepts_location(self, client, host, origin, method, fetch_site):
        return (
            ipaddress.IPv4Address(client) in self.network
            and host == self.host
            and (method != 'POST' or fetch_site != 'cross-site')
            and (origin == self.url if method == 'POST' else origin in (None, self.url))
        )

    def accepts_password(self, header):
        scheme, _, value = (header or '').partition(' ')
        return scheme.lower() == 'basic' and hmac.compare_digest(
            value.strip().encode('utf-8'), self.token
        )
