/**
 * An example for PlankSim: drives the arm to an angle and holds it there, using only the motor's encoder.
 *
 * <pre>
 * javac PlankSim.java ArmToAngle.java
 * python -m plank.sim run --settings simulation.yaml -- java -cp . ArmToAngle 45 6
 * </pre>
 */
public final class ArmToAngle {
  private static final double GAIN = 0.05; // duty for each degree off; not a number about the machine
  private static final double SLOW_DOWN = 0.004; // duty for each motor rpm; not a number about the machine
  /** Duty added at every message for each degree off, near the target: it holds the weight. */
  private static final double BUILD_UP = 0.002;

  public static void main(String[] arguments) throws Exception {
    double target = arguments.length > 0 ? Double.parseDouble(arguments[0]) : 45.0;
    double ratio = arguments.length > 1 ? Double.parseDouble(arguments[1]) : 6.0; // from Plank, in a real program
    double hold = 0.0;
    PlankSim sim = new PlankSim();
    while (sim.next()) {
      double angle = sim.positionRotations("ARM") / ratio * 360.0;
      double off = target - angle;
      if (Math.abs(off) < 15) {
        hold += BUILD_UP * off;
      }
      sim.setDuty("ARM", GAIN * off + hold - SLOW_DOWN * sim.velocityRpm("ARM"));
      sim.send();
    }
  }
}
