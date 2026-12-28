"""Register the provider's SIP trunk with LiveKit, once:  python -m app.trunk sip.provider.example +9180XXXXXXXX

The provider's username and password are asked for on screen and are not saved here.
Leave them empty if the provider allows your server by its IP address.
"""
import asyncio
import getpass
import sys

from livekit import api

from app.core.config import config


async def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    address, number = sys.argv[1:]
    trunk = api.SIPOutboundTrunkInfo(name="property-tax", address=address, numbers=[number], auth_username=input("SIP username: ").strip(), auth_password=getpass.getpass("SIP password: "))
    c = config()
    async with api.LiveKitAPI(c.livekit_url, c.livekit_api_key, c.livekit_api_secret) as lk:
        made = await lk.sip.create_outbound_trunk(api.CreateSIPOutboundTrunkRequest(trunk=trunk))
    print(f"Add these to backend/.env:\nSIP_TRUNK_ID={made.sip_trunk_id}\nSIP_CALLER_ID={number}")


if __name__ == "__main__":
    asyncio.run(main())
