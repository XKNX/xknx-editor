# .NET regex oracle

The `Pattern` of a text parameter is a .NET regular expression. `xknxeditor.prod.text_pattern`
translates it to Python's `re` and checks a value as `Regex.IsMatch` does. Windows only; nothing
here is needed at run time.

Record what .NET Framework (through Windows PowerShell 5.1) says for every pattern and value of
`packages/prod/tests/text_pattern/corpus.py`; the results are committed as
`packages/prod/tests/text_pattern/golden/is_match.json`, and the tests compare the translation
with them on every OS:

```
uv run python tools/dotnet_regex_oracle/record.py
```
