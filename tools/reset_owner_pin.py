"""Forgot the owner PIN? Run this ON THE HUB PC (the one that runs RedPhoto Studio):

    python tools/reset_owner_pin.py

It gives the first owner a new random 6 digit PIN, signs them out everywhere and prints the PIN here. It only works
on the hub because it writes the hub's own data folder; nobody on the network can do it.
"""
import os
import secrets
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import common, staff  # noqa: E402

common.conn()
owner = common.q1("SELECT * FROM staff WHERE roles LIKE '%owner%' ORDER BY active DESC, id LIMIT 1")
if not owner:
    print('No owner yet: start RedPhoto Studio once and it makes one.')
    sys.exit(1)
pin = f'{secrets.randbelow(900000) + 100000}'
while not staff._pin_free(pin, owner['id']):
    pin = f'{secrets.randbelow(900000) + 100000}'
salt = secrets.token_hex(8)
common.x('UPDATE staff SET pin_salt=?, pin_hash=?, pin_changed_at=?, active=1 WHERE id=?', (salt, staff._hash(pin, salt), common.now_s(), owner['id']))
print(f"New PIN for {owner['name']}: {pin}")
