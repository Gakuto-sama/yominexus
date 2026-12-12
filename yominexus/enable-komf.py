"""Optional one-time Komf configuration for compose.stack.yaml only."""
import getpass
import json
import subprocess
import sys

if not sys.stdin.isatty():
    sys.exit("Run interactively on the Docker host.")
user = input("Komga email: ").strip()
password = getpass.getpass("Komga password: ")
if not user or not password:
    sys.exit("Missing credentials.")
config = {"komga": {"baseUri": "http://komga:25600",
                    "komgaUser": user, "komgaPassword": password},
          "metadataProviders": {"defaultProviders": {"mangaDex": {"enabled": True}}}}
# Never pass credentials as command-line arguments or store them in the checkout.
script = """
set -eu
cd /config
if [ -e application.yml ] && [ "$(cat application.yml)" != '{"komga":{"baseUri":"http://komga:25600"}}' ]; then
    echo 'Existing Komf configuration. No changes made.' >&2
    exit 1
fi
umask 077
tmp=$(mktemp /config/config.XXXXXXXX)
cat > "$tmp"
mv "$tmp" application.yml
"""
subprocess.run(["docker", "compose", "exec", "-T", "komf", "sh", "-ec", script],
               input=json.dumps(config).encode(), check=True)
subprocess.run(["docker", "compose", "restart", "komf"], check=True)
