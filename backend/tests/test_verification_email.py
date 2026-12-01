import smtplib
from email.message import EmailMessage
from unittest.mock import Mock

import pytest
from pigfive.identity import learner_auth
from pigfive.settings import Settings
from pydantic import SecretStr


@pytest.mark.asyncio
async def test_missing_smtp_configuration_fails_instead_of_logging_a_code(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.delenv("PIGFIVE_EMAIL_DELIVERY_MODE", raising=False)
    settings = Settings(_env_file=None, env="test", smtp_host=None, smtp_from_address=None)
    monkeypatch.setattr(learner_auth, "get_settings", lambda: settings)

    with pytest.raises(learner_auth.EmailDeliveryError, match="smtp_not_configured"):
        await learner_auth.deliver_verification_code(email="learner@example.test", code="135790")
    assert "135790" not in caplog.text
    assert "learner@example.test" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("port", [465, 587])
async def test_smtp_sends_to_one_inbox_with_the_correct_tls_mode(
    monkeypatch: pytest.MonkeyPatch, port: int
) -> None:
    settings = Settings(
        _env_file=None,
        env="test",
        email_delivery_mode="smtp",
        smtp_host="smtp.example.test",
        smtp_port=port,
        smtp_from_address="PigFive <sender@example.test>",
        smtp_username="sender@example.test",
        smtp_password=SecretStr("test-app-password"),
        smtp_use_ssl=None,
        smtp_starttls=True,
    )
    monkeypatch.setattr(learner_auth, "get_settings", lambda: settings)
    smtp = Mock(spec=smtplib.SMTP)
    plain_connection = Mock(return_value=smtp)
    tls_connection = Mock(return_value=smtp)
    monkeypatch.setattr(smtplib, "SMTP", plain_connection)
    monkeypatch.setattr(smtplib, "SMTP_SSL", tls_connection)
    smtp.quit.side_effect = smtplib.SMTPServerDisconnected("closed after accepting delivery")

    await learner_auth.deliver_verification_code(email="learner@example.test", code="004216")

    if port == 465:
        tls_connection.assert_called_once()
        plain_connection.assert_not_called()
        smtp.starttls.assert_not_called()
    else:
        plain_connection.assert_called_once()
        tls_connection.assert_not_called()
        smtp.starttls.assert_called_once()
    smtp.login.assert_called_once_with("sender@example.test", "test-app-password")
    smtp.send_message.assert_called_once()
    message = smtp.send_message.call_args.args[0]
    assert isinstance(message, EmailMessage)
    assert "004216" in message.get_content()
    assert str(message["From"]) == "PigFive <sender@example.test>"
    assert str(message["To"]) == "learner@example.test"
    assert message["Message-ID"] and message["Date"]
    assert smtp.send_message.call_args.kwargs["to_addrs"] == ["learner@example.test"]
    smtp.close.assert_called_once()
