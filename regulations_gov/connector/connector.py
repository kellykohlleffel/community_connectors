"""
Regulations.gov connector - Syncs the public comments on federal rules from the Regulations.gov v4 API, for the
dockets named in the configuration: each docket, its documents (rules, notices, supporting material), its comments
with their text, and the metadata and links of the files attached to them.

Comments are read incrementally by last-modified time, one detail call per new or changed comment, within the API
key's hourly request limit. Submitter names, addresses and contact details are removed before any row is written.

See the Technical Reference documentation (https://fivetran.com/docs/connector-sdk/technical-reference)
and the Best Practices documentation (https://fivetran.com/docs/connector-sdk#connectordevelopmentbestpractices) for details
"""

# For comparing a docket's comment cursor before and after its turn
import copy

# For reading configuration from a JSON file
import json

# For checking the API key's characters
import re

# Import required classes from fivetran_connector_sdk
from fivetran_connector_sdk import Connector

# For the setup form and the result type returned by its setup test
from fivetran_connector_sdk import ConfigurationForm, Test

# For enabling Logs in your connector code
from fivetran_connector_sdk import Logging as log

# For supporting Data operations like upsert(), update(), delete() and checkpoint()
from fivetran_connector_sdk import Operations as op

# The paced, retrying client for the Regulations.gov API
import regulations_client as api

# The reads of one docket, the cursors in state, and the sync's budget and counts
from docket_sync import (
    COMMENTS_STATE,
    NEXT_COMMENT_DOCKET_STATE,
    SyncProgress,
    prepare_state,
    sync_comments,
    sync_docket,
    sync_documents,
)

# The setup form's field layout, kept in its own module so the connector stays readable
from setup_form import build_form

# Every destination table, and the error for a record that cannot be keyed
from tables import TABLE_CONFIG, RecordLayoutError

# An API key is sent in a request header, which carries printable ASCII without spaces
__API_KEY_PATTERN = re.compile(r"[\x21-\x7e]+\Z")

# Configuration defaults and limits. The default stays under the 1,000 requests an hour a standard api.data.gov key
# allows, leaving room for the docket, document and list requests of the same sync.
__DEFAULT_MAX_DETAIL_CALLS_PER_SYNC = 900
__MAX_DETAIL_CALLS_PER_SYNC_CEILING = 100000
__MAX_DOCKETS = 50


def _is_placeholder(value) -> bool:
    """
    Check for an unset value or an unedited angle-bracket placeholder.

    Args:
        value: the configuration value to check

    Returns:
        True when the value is missing, empty, or a <PLACEHOLDER> string
    """
    if value is None:
        return True
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    return not stripped or (stripped.startswith("<") and stripped.endswith(">"))


def _optional_str(configuration: dict, key: str, default: str) -> str:
    """
    Read an optional setting, treating a missing, blank or placeholder value as unset.

    Args:
        configuration: a dictionary that holds the configuration settings for the connector.
        key: the configuration key to read
        default: the value to use when the key is unset

    Returns:
        The configured value as a stripped string, or the default
    """
    value = configuration.get(key)
    if _is_placeholder(value):
        return default
    return str(value).strip()


def _required_str(configuration: dict, key: str) -> str:
    """
    Read a required setting.

    Args:
        configuration: a dictionary that holds the configuration settings for the connector.
        key: the configuration key to read

    Returns:
        The configured value as a stripped string

    Raises:
        ValueError: if the key is missing, blank, not a string, or still a placeholder
    """
    value = configuration.get(key)
    if _is_placeholder(value) or not isinstance(value, str):
        raise ValueError(f"Missing required configuration value: {key}")
    return value.strip()


def parse_api_key_config(value: str) -> str:
    """
    Check the API key's characters. The message never repeats the key.

    Args:
        value: the configured text

    Returns:
        The API key

    Raises:
        ValueError: if the key holds a space or a character outside printable ASCII
    """
    if not __API_KEY_PATTERN.match(value):
        raise ValueError(
            "api_key must not contain spaces or characters outside printable ASCII; copy the key again"
        )
    return value


def parse_docket_ids_config(value: str) -> list:
    """
    Parse the comma-separated docket ids.

    Args:
        value: such as "EPA-HQ-OW-2022-0114,EPA-HQ-OPPT-2020-0549"

    Returns:
        The docket ids in the order given, without duplicates. The API reads ids in any case, so two entries that
        differ only in case are one docket, and the first spelling is kept

    Raises:
        ValueError: if an entry is not shaped like a Regulations.gov docket id, or there are none or too many
    """
    docket_ids = []
    for part in value.split(","):
        docket_id = part.strip()
        if not docket_id:
            continue
        if not api.ID_PATTERN.match(docket_id):
            raise ValueError(
                "docket_ids must be comma-separated Regulations.gov docket IDs, such as EPA-HQ-OW-2022-0114"
            )
        if docket_id.upper() not in {known.upper() for known in docket_ids}:
            docket_ids.append(docket_id)
    if not docket_ids:
        raise ValueError("Missing required configuration value: docket_ids")
    if len(docket_ids) > __MAX_DOCKETS:
        raise ValueError(f"docket_ids may name at most {__MAX_DOCKETS} dockets")
    return docket_ids


def parse_positive_int_config(key: str, value: str, ceiling: int) -> int:
    """
    Parse a positive whole number with a ceiling.

    Args:
        key: the configuration key, for the error message
        value: the configured text
        ceiling: the largest value allowed

    Returns:
        The number

    Raises:
        ValueError: if the value is not a whole number between 1 and the ceiling
    """
    # int() also reads digits from other scripts, a sign, underscores and spaces, so only ASCII digits are accepted
    if not (value.isascii() and value.isdecimal()):
        raise ValueError(f"{key} must be a whole number")
    number = int(value)
    if number <= 0 or number > ceiling:
        raise ValueError(f"{key} must be between 1 and {ceiling}")
    return number


def validate_configuration(configuration: dict) -> dict:
    """
    Validate the configuration dictionary to ensure all required parameters are present and valid.

    api_key and docket_ids are required; max_detail_calls_per_sync takes its default when it is missing, blank or
    a placeholder.

    Args:
        configuration: a dictionary that holds the configuration settings for the connector.

    Returns:
        The parsed settings

    Raises:
        ValueError: if any configuration parameter is missing or invalid.
    """
    return {
        "api_key": parse_api_key_config(_required_str(configuration, "api_key")),
        "docket_ids": parse_docket_ids_config(_required_str(configuration, "docket_ids")),
        "max_detail_calls_per_sync": parse_positive_int_config(
            "max_detail_calls_per_sync",
            _optional_str(
                configuration,
                "max_detail_calls_per_sync",
                str(__DEFAULT_MAX_DETAIL_CALLS_PER_SYNC),
            ),
            __MAX_DETAIL_CALLS_PER_SYNC_CEILING,
        ),
    }


def schema(configuration: dict):
    """
    Define the schema function which lets you configure the schema your connector delivers.
    See the technical reference documentation for more details on the schema function:
    https://fivetran.com/docs/connector-sdk/technical-reference/connector-sdk-methods#schema
    Args:
        configuration: a dictionary that holds the configuration settings for the connector.
    """
    return [
        {"table": table_name, "primary_key": config["primary_key"], "columns": config["columns"]}
        for table_name, config in TABLE_CONFIG.items()
    ]


def comment_order(docket_ids: list, state: dict) -> list:
    """
    Order the dockets for reading comments. A sync that used up its detail-call budget saved the docket after the
    one it stopped in, and the next sync starts there, so a large docket cannot hold back the others.

    Args:
        docket_ids: the configured dockets
        state: the sync state

    Returns:
        The dockets, starting from the saved one when it is still configured
    """
    start = state.get(NEXT_COMMENT_DOCKET_STATE)
    index = docket_ids.index(start) if start in docket_ids else 0
    return docket_ids[index:] + docket_ids[:index]


def save_state(state: dict, progress: SyncProgress):
    """
    Report what the sync skipped since the last checkpoint, then checkpoint the whole state.

    Args:
        state: the sync state, which always holds every comment cursor
        progress: the sync's counts
    """
    # Warnings are sent with the checkpoint that commits their rows, so a later failure cannot lose them
    if progress.comments_not_found:
        message = (
            f"Skipped {progress.comments_not_found} comment(s) the API listed and then reported as not found. "
            "A comment is read again when its record changes."
        )
        log.warning(message)
        op.warning(message)
        progress.comments_not_found = 0
    if progress.comments_without_posted_date:
        message = (
            f"Skipped {progress.comments_without_posted_date} comment(s) whose posting date was missing or not a "
            f"date and time, and deleted {progress.withdrawn_comments_deleted} of them that were withdrawn, with "
            "their text cleared and their attachment rows. A comment is read again when its record changes."
        )
        log.warning(message)
        op.warning(message)
        progress.comments_without_posted_date = 0
        progress.withdrawn_comments_deleted = 0
    if progress.attachments_unconfirmed:
        message = (
            f"Kept the attachment rows of {progress.attachments_unconfirmed} comment(s) whose detail response did "
            "not include every attachment the comment lists, so no attachment of theirs was deleted."
        )
        log.warning(message)
        op.warning(message)
        progress.attachments_unconfirmed = 0
    if progress.future_dated:
        message = (
            f"Read {progress.future_dated} record(s) whose lastModifiedDate is later than the time they were "
            "read. The saved position stays at the time this sync started, so these records are read again by "
            "later syncs until their time passes."
        )
        log.warning(message)
        op.warning(message)
        progress.future_dated = 0
    if progress.bad_times:
        message = (
            f"Stored {progress.bad_times} date value(s) as null because the API sent them in a form that is not "
            "a date and time."
        )
        log.warning(message)
        op.warning(message)
        progress.bad_times = 0

    # Save the progress by checkpointing the state. This is important for ensuring that the sync process can resume
    # from the correct position in case of next sync or interruptions.
    # You should checkpoint even if you are not using incremental sync, as it tells Fivetran it is safe to write to destination.
    # For large datasets, checkpoint regularly (e.g., every N records) not only at the end.
    # Learn more about how and where to checkpoint by reading our best practices documentation
    # (https://fivetran.com/docs/connector-sdk/best-practices#optimizingperformancewhenhandlinglargedatasets).
    op.checkpoint(state=state)


def update(configuration: dict, state: dict):
    """
    Define the update function, which is a required function, and is called by Fivetran during each sync.
    See the technical reference documentation for more details on the update function
    https://fivetran.com/docs/connector-sdk/technical-reference/connector-sdk-methods#update
    Args:
        configuration: A dictionary containing connection details
        state: A dictionary containing state information from previous runs
        The state dictionary is empty for the first sync or for any full re-sync
    """
    log.warning("Example: Source Examples : Regulations.gov")

    settings = validate_configuration(configuration)
    prepare_state(state)
    progress = SyncProgress(settings["max_detail_calls_per_sync"])
    client = api.RegulationsClient(settings["api_key"])

    def save():
        save_state(state, progress)

    # A docket that fails is held until the other dockets are read, so one bad docket does not stop the rest. The
    # first failure is raised at the end.
    docket_failure = None
    failed_dockets = set()
    complete = True

    def hold(docket_id, error):
        nonlocal docket_failure
        log.warning(
            f"Docket {docket_id} failed and the sync fails after the other dockets: {error}"
        )
        failed_dockets.add(docket_id)
        if docket_failure is None:
            docket_failure = error

    try:
        # Every docket's own row and documents first: they take few requests, and the comments may use up the
        # sync's budget
        for docket_id in settings["docket_ids"]:
            try:
                sync_docket(client, docket_id, progress)
                sync_documents(client, docket_id, state, progress, save)
            except api.RateLimitReachedError:
                raise
            except (api.RegulationsApiError, RecordLayoutError) as e:
                hold(docket_id, e)
        save()
        docket_ids = settings["docket_ids"]

        def start_next_sync_after(docket_id, cursor_before):
            # The next sync starts with the docket after this one when this one's comment cursor moved, and with
            # this one again when it did not, so a docket whose turn ends before its first comment keeps its turn
            if state[COMMENTS_STATE].get(docket_id) != cursor_before:
                docket_id = docket_ids[(docket_ids.index(docket_id) + 1) % len(docket_ids)]
            state[NEXT_COMMENT_DOCKET_STATE] = docket_id

        for docket_id in comment_order(docket_ids, state):
            if docket_id in failed_dockets:
                continue
            cursor_before = copy.deepcopy(state[COMMENTS_STATE].get(docket_id))
            try:
                if not sync_comments(client, docket_id, state, progress, save):
                    complete = False
                    start_next_sync_after(docket_id, cursor_before)
                    log.info(
                        f"Read {progress.detail_calls} comment(s), the most one sync reads "
                        "(max_detail_calls_per_sync). The next sync continues from the saved cursor, "
                        f"starting with docket {state[NEXT_COMMENT_DOCKET_STATE]}."
                    )
                    break
            except api.RateLimitReachedError:
                # As when the budget runs out, so a stop on the hourly limit does not give one docket every sync
                start_next_sync_after(docket_id, cursor_before)
                raise
            except (api.RegulationsApiError, RecordLayoutError) as e:
                hold(docket_id, e)
        if complete:
            state.pop(NEXT_COMMENT_DOCKET_STATE, None)
    except api.RateLimitReachedError as e:
        # The hourly limit resets on the hour, so the sync ends here and the next one resumes from the cursor
        complete = False
        message = (
            f"Stopped after {client.request_count} request(s): the API key's hourly request limit is reached "
            f"({e}). The next sync continues from the saved cursor."
        )
        log.warning(message)
        op.warning(message)
    finally:
        client.close()

    save()
    if docket_failure is not None:
        raise docket_failure
    summary = ", ".join(f"{name} {count}" for name, count in sorted(progress.rows_written.items()))
    log.info(
        f"Sync {'complete' if complete else 'paused'} after {client.request_count} request(s): "
        f"{summary or 'no new or changed rows'}"
    )


def verify_api_access(configuration: dict):
    """
    Setup test: validate the configuration and read each configured docket.

    Args:
        configuration: a dictionary that holds the configuration settings for the connector.

    Returns:
        Test().success() or Test().failure(reason)
    """
    test = Test()
    try:
        settings = validate_configuration(configuration)
    except ValueError as e:
        return test.failure(str(e))
    client = api.RegulationsClient(settings["api_key"])
    try:
        for docket_id in settings["docket_ids"]:
            api.fetch_docket(client, docket_id)
    except api.RegulationsNotFoundError:
        return test.failure(f"Docket {docket_id} was not found on Regulations.gov")
    except api.RegulationsApiError as e:
        return test.failure(f"The Regulations.gov API could not be read: {e}")
    finally:
        client.close()
    return test.success()


def configuration_form() -> ConfigurationForm:
    """
    Declare the setup form Fivetran renders for this connector and the setup test it can run.

    The field layout lives in setup_form.py; this function supplies the defaults and the setup test, which needs
    the connector's own validation code.

    Returns:
        ConfigurationForm with one field per configuration key and one setup test
    """
    return build_form(
        defaults={"max_detail_calls_per_sync": __DEFAULT_MAX_DETAIL_CALLS_PER_SYNC},
        tests=[("Read the configured dockets from the Regulations.gov API", verify_api_access)],
    )


# Create the connector object using the schema and update functions
connector = Connector(update=update, schema=schema, configuration_form=configuration_form)

# Check if the script is being run as the main module.
# This is Python's standard entry method allowing your script to be run directly from the command line or IDE 'run' button.
#
# IMPORTANT: The recommended way to test your connector is using the Fivetran debug command:
#   fivetran debug
#
# This local testing block is provided as a convenience for quick debugging during development,
# such as using IDE debug tools (breakpoints, step-through debugging, etc.).
# Note: This method is not called by Fivetran when executing your connector in production.
# Always test using 'fivetran debug' prior to finalizing and deploying your connector.
if __name__ == "__main__":
    # Open the configuration.json file and load its contents
    with open("configuration.json", "r") as f:
        configuration = json.load(f)

    # Test the connector locally
    connector.debug(configuration=configuration)
