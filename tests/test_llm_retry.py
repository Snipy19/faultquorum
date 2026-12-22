from unittest.mock import Mock

import httpx
import pytest
from groq import APIStatusError

from utils import llm_helper


@pytest.mark.parametrize(("status", "attempts"), [(401, 1), (429, 3), (503, 3)])
def test_provider_retry_policy_distinguishes_permanent_and_transient_errors(monkeypatch, status, attempts):
    request = httpx.Request("POST", "https://provider.example.com/completions")
    error = APIStatusError("Provider test response", response=httpx.Response(status, request=request), body=None)
    llm = Mock()
    llm.invoke.side_effect = error
    delay = Mock()
    monkeypatch.setattr(llm_helper.time, "sleep", delay)

    with pytest.raises(APIStatusError):
        llm_helper.invoke_with_retry(llm, "Test analysis")

    assert llm.invoke.call_count == attempts
    assert [call.args[0] for call in delay.call_args_list] == [1.0, 2.0][:attempts - 1]
