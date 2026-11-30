"""Developer and operator commands. Schedule only after release approval."""
import click
from cryptography.fernet import InvalidToken
from sqlalchemy.exc import SQLAlchemyError

from app import db
from app.giveaway import GiveawayError, deliver_pending, lock_campaign, purge_unsuccessful, utcnow


def register_giveaway_cli(app):
    @app.cli.command('giveaway-deliver')
    @click.argument('slug')
    def deliver(slug):
        try:
            deliver_pending(slug)
        except GiveawayError as error:
            raise click.ClickException(str(error)) from None
        except (SQLAlchemyError, InvalidToken):
            db.session.rollback()
            raise click.ClickException('Giveaway storage or decryption failed.') from None

    @app.cli.command('giveaway-retention')
    @click.argument('slug')
    @click.option('--actor', required=True, help='Operator or service identity recorded in the audit trail.')
    def retention(slug, actor):
        if not 1 <= len(actor) <= 76 or not actor.isascii() or not all(char.isalnum() or char in '._:-' for char in actor):
            raise click.ClickException('Use a non-personal audit identity.')
        try:
            campaign = lock_campaign(slug)
            deleted = purge_unsuccessful(campaign, f'cli:{actor}', utcnow())
            db.session.commit()
        except GiveawayError as error:
            db.session.rollback()
            raise click.ClickException(str(error)) from None
        except (SQLAlchemyError, InvalidToken):
            db.session.rollback()
            raise click.ClickException('Giveaway storage or decryption failed.') from None
        click.echo(f'Deleted {deleted} unsuccessful entry records.')
