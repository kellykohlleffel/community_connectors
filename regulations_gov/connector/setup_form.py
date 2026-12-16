"""Setup form for the Regulations.gov connector. One field per configuration.json key."""

# For declaring the setup form and its fields
from fivetran_connector_sdk import ConfigurationForm, form_field


def build_form(defaults: dict, tests: list) -> ConfigurationForm:
    """
    Build the setup form from the connector's defaults and setup tests.

    Args:
        defaults: the default of every optional configuration key, shown in the field descriptions
        tests: (label, function) pairs; each function takes the configuration dict and returns
            Test().success() or Test().failure(reason)

    Returns:
        ConfigurationForm with one field per configuration key and the given setup tests
    """
    form = ConfigurationForm()
    form.add_field(
        form_field.TextField(
            name="api_key",
            label="api.data.gov API key",
            required=True,
            field_type=form_field.TextField.password,
            description=(
                "A key from api.data.gov/signup. A standard key allows 1,000 requests an hour. "
                "The connector only reads."
            ),
        )
    )
    form.add_field(
        form_field.TextField(
            name="docket_ids",
            label="Docket IDs",
            required=True,
            description="Comma-separated Regulations.gov docket IDs to sync.",
            placeholder="EPA-HQ-OW-2022-0114",
        )
    )
    form.add_field(
        form_field.TextField(
            name="max_detail_calls_per_sync",
            label="Comments read per sync",
            description=(
                "The most comments one sync reads, at one request each. The next sync continues where "
                f"this one stopped. Optional. Defaults to {defaults['max_detail_calls_per_sync']}."
            ),
            placeholder=str(defaults["max_detail_calls_per_sync"]),
        )
    )
    for label, func in tests:
        form.add_test(label=label, func=func)
    return form
