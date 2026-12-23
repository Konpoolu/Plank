# Example: an FRC robot program that takes its numbers from Plank

A small program in Java with WPILib 2026 and CTRE Phoenix 6. The left stick turns one arm, and the dashboard shows its
angle. The machine is the invented robot of Plank's tests (project `demo`), never a real one.

## What to look at
| File | Why |
|---|---|
| `CLAUDE.md` | Tells Claude Code to take every number about the machine from Plank and never to guess one |
| `.mcp.json` | Connects Claude Code to Plank. The address and the token come from environment variables |
| `src/main/java/frc/robot/Constants.java` | The numbers, each with its place in Plank and its CAD version. The lift is left out, because its CAD names no CAN ID |
| `src/main/java/frc/robot/Arm.java` | Gives the gear ratio to the motor, so every angle depends on it |
| `src/test/java/frc/robot/ArmTest.java` | Turns a simulated motor and checks the arm's angle |

The test proves that the program uses the ratio in `Constants.java`. It cannot know whether that ratio is the robot's:
that is what the place and version beside it are for.

## Run the tests
Install [WPILib 2026](https://docs.wpilib.org/en/stable/docs/zero-to-robot/step-2/wpilib-setup.html) and run
`./gradlew test` in its terminal, or "WPILib: Test Robot Code" in its VS Code. The first run needs the internet.

With another Java 17 on Windows, two things went wrong with Oracle's 17.0.11 of 2024:
- "PKIX path building failed": that Java does not know the issuer of the WPILib site's certificate. Let it use the
  list of Windows: `./gradlew test "-Djavax.net.ssl.trustStoreType=WINDOWS-ROOT" "-Djavax.net.ssl.trustStore=NUL"`.
- A crash in `msvcp140.dll`: that Java brings an older C++ library than WPILib needs. Use another Java 17.

## Use it with your own robot
1. Make a token for your AI tool and set `PLANK_TOKEN` ([docs/ai-tools.md](../../docs/ai-tools.md)). Set `PLANK_URL` to your
   server's address, without a `/` at the end.
2. Copy `CLAUDE.md` and `.mcp.json` into your robot program, and write your project's name in `CLAUDE.md`.
3. Start `claude` there and ask: "Put the numbers of the arm into Constants.java." After a designer's push, ask: "The
   designers pushed a new version. Update the constants."

Read what it changed before you run it on a robot, and make sure that the robot was built like the CAD.

`build.gradle`, `settings.gradle` and `gradle/wrapper/gradle-wrapper.properties` are WPILib's own templates, slightly changed. `vendordeps/` holds
CTRE's file, unchanged.
