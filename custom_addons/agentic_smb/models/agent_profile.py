PROFILE_KEY = 'i3-luna-1'
PROFILE = {
    'version': PROFILE_KEY, 'provider': 'openai', 'model': 'gpt-6-luna',
    'api': 'responses', 'reasoning_effort': 'none', 'store': False,
    'max_input_tokens': 10000, 'max_output_tokens': 1000,
    'input_micro_usd_per_10_tokens': 1, 'output_micro_usd_per_10_tokens': 5,
    'pricing_date': '2026-11-06', 'max_calls': 4, 'max_tool_calls': 4,
    'prompt_version': 'smb-synthetic-spend-1', 'tool_registry_version': 'smb-readonly-1',
    'trace_destination': 'local_and_odoo',
}
I4_PROFILE = dict(PROFILE, version='i4-luna-1', prompt_version='smb-knowledge-spend-1', tool_registry_version='smb-knowledge-1')
PROFILES = {PROFILE_KEY: PROFILE, I4_PROFILE['version']: I4_PROFILE}


def cost_micro(input_tokens, output_tokens, profile=PROFILE):
    return (input_tokens * profile['input_micro_usd_per_10_tokens'] + output_tokens * profile['output_micro_usd_per_10_tokens'] + 9) // 10
