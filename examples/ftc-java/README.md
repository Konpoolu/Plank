# Example: an FTC robot program that takes its numbers from Plank

Team code for the FTC SDK 12.0 (season 2026/2027) in Java 8, with
[SolversLib](https://docs.seattlesolvers.com/) 0.3.6 and [Pedro Pathing](https://pedropathing.com/) 3.0.2. The left stick
turns one arm, and the Driver Station shows its angle. The machine is the invented robot of Plank's tests (project
`demo`), never a real one.

## What to look at
| File | Why |
|---|---|
| `CLAUDE.md` | Tells Claude Code to take every number about the machine from Plank and never to guess one |
| `.mcp.json` | Connects Claude Code to Plank. The address and the token come from environment variables |
| `TeamCode/.../Constants.java` | The numbers, each with its place in Plank and its CAD version. The lift and Pedro Pathing's constants are left out, with the reasons Plank gives |
| `TeamCode/.../Arm.java` | A SolversLib subsystem. The gear ratio turns encoder counts into degrees of the arm |
| `TeamCode/.../ArmTeleOp.java` | The OpMode: a SolversLib `CommandOpMode` |
| `TeamCode/src/test/.../ArmTest.java` | Runs on the computer and fails if the arm leaves the ratio out |
| `build.dependencies.gradle`, `TeamCode/build.gradle` | The FTC SDK's own files, with SolversLib, Pedro Pathing and JUnit added |

The invented robot has no drive or odometry pods in its CAD, so Pedro Pathing is installed but has nothing to follow yet.
Its constants come from Plank as soon as the designers add them, and Pedro's tuners find the rest.

The test proves that the program uses the ratio in `Constants.java`. It cannot know whether that ratio is the robot's:
that is what the place and version beside it are for.

## Use it
1. Make your own copy of [FtcRobotController](https://github.com/FIRST-Tech-Challenge/FtcRobotController) at tag `v12.0`,
   and open it in Android Studio (Narwhal 3 Feature Drop or newer).
2. Copy `build.dependencies.gradle` and `TeamCode/` from here over the files of the same name, and `CLAUDE.md` and
   `.mcp.json` into its top folder. Write your project's name in `CLAUDE.md`.
3. Make a token for your AI tool and set `PLANK_TOKEN` ([docs/ai-tools.md](../../docs/ai-tools.md)). Set `PLANK_URL` to
   your server's address, without a `/` at the end.
4. Start `claude` there and ask: "Put the numbers of the arm into Constants.java." After a designer's push, ask: "The
   designers pushed a new version. Update the constants."
5. Run the tests: `./gradlew :TeamCode:testDebugUnitTest`. Build and install as usual from Android Studio.

Read what it changed before you run it on a robot, and make sure that the robot was built like the CAD.

With Oracle's Java 17.0.11 of 2024, Gradle could not download from some sites ("PKIX path building failed"). Letting
Java use the certificates of Windows helped: set `JAVA_TOOL_OPTIONS` to
`-Djavax.net.ssl.trustStoreType=WINDOWS-ROOT -Djavax.net.ssl.trustStore=NUL`. Android Studio's own Java did not need it.
