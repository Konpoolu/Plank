# Robot program

FTC SDK 12.0 in Java 8, with SolversLib 0.3.6 and Pedro Pathing 3.0.2. The machine is the Plank project `demo`.

- Every number about the machine comes from Plank and stands in `TeamCode/.../Constants.java`, nowhere else. Never take
  one from memory or from older code, and never guess one.
- Beside each constant, write its place and version as Plank gives them, such as `CAD.md > Motors > Named motors, v0001`.
- If Plank says "not in cache", "not extracted" or "unclear", leave the constant out, write the reason in a comment and
  tell the programmer.
- A motor's name in the robot configuration is Plank's name for it in small letters, such as `arm` for ARM.
- Asked to update the constants: compare every one with the newest version, change only what differs, correct the places
  and versions, then run `./gradlew :TeamCode:testDebugUnitTest`.
- Numbers that are not about the machine, such as the most power the stick may give, have a comment that says so.
- The code must stay Java 8: no `var`, records or text blocks.
