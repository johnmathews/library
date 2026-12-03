# Bundled password data

`common-passwords.txt` is the offline common-password list that
`library.auth.password_policy` refuses, one password per line.

- **Source:** SecLists, `Passwords/Common-Credentials/10k-most-common.txt`,
  from <https://github.com/danielmiessler/SecLists>, retrieved 2026-12-02.
  The file is byte-identical to the upstream file (10,001 lines).
- **SHA-256:** `68782d6a4a19a4768d5f15dd66bd534e7a33055cc755411e33f16d18c50fdcce`.
  The same value is pinned as `COMMON_PASSWORDS_SHA256` in
  `password_policy.py`. A test checks the two agree, and the compose-smoke CI
  job runs `python -m library.auth.password_policy --check` inside the built
  image, so a list that is committed but missing from the image fails CI.
- **Licence:** MIT, reproduced below as the licence requires.

To replace the list, swap the file, update the hash in `password_policy.py`
and in this README, and record the new source here.

## Licence of `common-passwords.txt`

```text
MIT License

Copyright (c) 2018 Daniel Miessler

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
