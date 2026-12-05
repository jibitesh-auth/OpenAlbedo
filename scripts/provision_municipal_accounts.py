"""
CLI Provisioning Utility for OpenAlbedo Municipal Government Accounts.

Usage:
    python scripts/provision_municipal_accounts.py --email commissioner@bmc.gov.in --name "Municipal Commissioner" --role municipal_admin --jurisdiction BMC-ALL
"""

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from openalbedo.storage import PlatformStore, VALID_JURISDICTIONS
from openalbedo.storage.auth import MUNICIPAL_ROLES


def main() -> None:
    parser = argparse.ArgumentParser(description="Provision an authorized OpenAlbedo municipal government account")
    parser.add_argument("--email", required=True, help="Official municipal email address")
    parser.add_argument("--name", required=True, help="Full name of authorized officer")
    parser.add_argument("--role", default="municipal_officer", choices=sorted(MUNICIPAL_ROLES), help="RBAC municipal role")
    parser.add_argument("--jurisdiction", default="BMC-ALL", choices=sorted(VALID_JURISDICTIONS), help="Assigned jurisdiction")
    parser.add_argument("--department", default="Bhubaneswar Municipal Corporation", help="Municipal department")
    parser.add_argument("--designation", default="Urban Heat Officer", help="Official designation")
    parser.add_argument("--employee-id", default="", help="Employee / Officer ID")
    parser.add_argument("--password", default="", help="Optional password (prompts securely if omitted)")
    args = parser.parse_args()

    pwd = args.password.strip()
    if not pwd:
        pwd = getpass.getpass("Enter account password (min 8 chars): ").strip()

    store = PlatformStore(auto_hydrate=False)
    user = store.create_user(
        email=args.email,
        full_name=args.name,
        password=pwd,
        role=args.role,
        jurisdiction=args.jurisdiction,
        department=args.department,
        designation=args.designation,
        employee_id=args.employee_id,
    )
    store.record_audit(
        action="cli_provision_municipal_user",
        resource_type="user",
        resource_id=user.user_id,
        details={"email": user.email, "role": user.role, "jurisdiction": user.jurisdiction},
    )
    print(f"[OK] Provisioned {user.role} ({user.user_id}) -> {user.email} [{user.jurisdiction}]")


if __name__ == "__main__":
    main()
