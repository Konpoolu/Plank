# Robot program

WPILib 2026 in Java, with CTRE Phoenix 6. The machine is the Plank project `demo`.

- Every number about the machine comes from Plank and stands in `Constants.java`, nowhere else. Never take one from
  memory or from older code, and never guess one.
- Beside each constant, write its place and version as Plank gives them, such as `CAD.md > Motors > Named motors, v0001`.
- If Plank says "not in cache", "not extracted" or "unclear", leave the constant out, write the reason in a comment and
  tell the programmer.
- Asked to update the constants: compare every one with the newest version, change only what differs, correct the places
  and versions, then run `./gradlew test`.
- Numbers that are not about the machine, such as a joystick's port, have a comment that says so.
