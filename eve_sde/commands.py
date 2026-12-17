"""bench commands for the SDE.

    bench --site <site> eve-sde-update [--force]
    bench --site <site> eve-sde-status
    bench --site <site> eve-sde-rollback
"""

import json

import click
from frappe.commands import get_site, pass_context


def _connect(context):
	import frappe

	frappe.init(site=get_site(context))
	frappe.connect()


@click.command("eve-sde-update")
@click.option("--force", is_flag=True, help="Rebuild even if the latest release is already current.")
@pass_context
def eve_sde_update(context, force=False):
	"""Download CCP's latest SDE release into a new SQLite file and switch to it."""
	import frappe

	from eve_sde import sde_service

	_connect(context)
	try:
		result = sde_service.update_sde(force=force, log=lambda m: click.echo(f"  {m}"))
		if result.changed:
			click.secho(f"SDE {result.release} (build {result.build_number}) loaded in {result.seconds}s", fg="green")
			click.echo(json.dumps(result.counts, indent=1))
		else:
			click.echo(f"SDE {result.release} is already current.")
	finally:
		frappe.destroy()


@click.command("eve-sde-status")
@pass_context
def eve_sde_status(context):
	"""Show the current SDE release and the releases on disk."""
	import frappe

	from eve_sde import sde_service

	_connect(context)
	try:
		click.echo(json.dumps(sde_service.status(), indent=1, default=str))
	finally:
		frappe.destroy()


@click.command("eve-sde-rollback")
@pass_context
def eve_sde_rollback(context):
	"""Switch back to the previous SDE release kept on disk."""
	import frappe

	from eve_sde import sde_service

	_connect(context)
	try:
		click.secho(f"SDE now on {sde_service.rollback()}", fg="yellow")
	finally:
		frappe.destroy()


commands = [eve_sde_update, eve_sde_status, eve_sde_rollback]
