"""Check the SDK interfaces affected by the 0.1.20.post1 deprecation backport."""
import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect, select

from openjiuwen.core.common.clients.connector_pool import ConnectorPoolConfig
from openjiuwen.core.common.clients.http_client import SessionConfig
from openjiuwen.core.common.utils.schema_utils import SchemaUtils
from openjiuwen.core.memory.manage.mem_model.db_model import Base, MemoryMeta, ScopeUserMapping, UserMessage


def test_client_configuration_retains_its_constraints():
    pool = ConnectorPoolConfig(limit=3)
    assert pool.limit == 3
    with pytest.raises(ValidationError):
        pool.limit = 4
    with pytest.raises(ValidationError):
        ConnectorPoolConfig(limit=0)
    with pytest.raises(ValidationError):
        ConnectorPoolConfig(unrecognised=True)
    with pytest.raises(ValidationError):
        SessionConfig(unrecognised=True)
    auth = object()
    assert SessionConfig(auth=auth).auth is auth


@pytest.mark.parametrize(("field", "accepted", "rejected"), [
    ({"type": "string", "enum": ["draft", "approved"]}, "draft", "archived"),
    ({"type": "integer", "enum": [0, 5]}, 5, 3),
])
def test_enum_is_preserved_in_the_generated_schema(field, accepted, rejected):
    schema = {"type": "object", "properties": {"choice": field}, "required": ["choice"]}
    model = SchemaUtils.get_schema_class(schema)
    generated = model.model_json_schema()
    assert generated["properties"]["choice"]["enum"] == field["enum"]
    validator = Draft202012Validator(generated)
    assert validator.is_valid({"choice": accepted})
    assert not validator.is_valid({"choice": rejected})
    assert SchemaUtils.format_with_schema({"choice": accepted}, schema) == {"choice": accepted}


def test_sqlite_mappings_inherit_the_same_columns_and_keys():
    engine = create_engine("sqlite://")
    try:
        Base.metadata.create_all(engine)
        examples = [
            (UserMessage.__table__, ("message_id",), {"message_id": "m", "user_id": "u", "scope_id": "s", "content": "ok"}),
            (ScopeUserMapping.__table__, ("user_id", "scope_id"), {"user_id": "u", "scope_id": "s"}),
            (MemoryMeta.__table__, ("table_name",), {"table_name": "user_message", "schema_version": "v1"}),
        ]
        with engine.begin() as connection:
            catalog = inspect(connection)
            for table, keys, values in examples:
                actual_keys = catalog.get_pk_constraint(table.name)["constrained_columns"]
                assert tuple(actual_keys) == keys
                connection.execute(table.insert().values(**values))
                row = connection.execute(select(table)).mappings().one()
                assert {key: row[key] for key in values} == values
    finally:
        engine.dispose()
