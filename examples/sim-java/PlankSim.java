import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.PrintStream;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Connects a Java robot program to Plank's simulation (docs/simulation.md). Java 8 and no libraries, so that
 * an FRC or an FTC project can copy it as it is.
 *
 * <p>Every 20 ms of simulated time the simulation sends one line, and waits for one line back. Read with
 * {@link #next()}, ask for each motor's encoder, set each motor's duty, then {@link #send()}.
 */
public final class PlankSim {
  private static final Pattern MOTOR = Pattern.compile(
      "\"([A-Za-z0-9_]+)\": \\{\"position_rot\": ([-+0-9.eE]+), \"velocity_rpm\": ([-+0-9.eE]+)\\}");
  private static final Pattern TIME = Pattern.compile("^\\{\"t\": ([-+0-9.eE]+)");

  private final BufferedReader in;
  private final PrintStream out;
  private final Map<String, double[]> motors = new LinkedHashMap<String, double[]>();
  private final Map<String, Double> duties = new LinkedHashMap<String, Double>();
  private double time;

  public PlankSim() {
    in = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
    out = System.out;
  }

  /** Waits for the simulation's next line. False when the simulation has ended. */
  public boolean next() throws IOException {
    String line = in.readLine();
    if (line == null) {
      return false;
    }
    Matcher time = TIME.matcher(line);
    if (!time.find()) {
      throw new IOException("The simulation sent a line this adapter does not know: update PlankSim.java");
    }
    this.time = Double.parseDouble(time.group(1));
    motors.clear();
    Matcher motor = MOTOR.matcher(line);
    while (motor.find()) {
      motors.put(motor.group(1), new double[] {
          Double.parseDouble(motor.group(2)), Double.parseDouble(motor.group(3))});
    }
    duties.clear();
    return true;
  }

  /** Simulated seconds since the start. */
  public double time() {
    return time;
  }

  /** Motor rotations since the start, as the motor controller's encoder counts them. */
  public double positionRotations(String motor) {
    return reading(motor)[0];
  }

  /** The motor's speed in rpm. */
  public double velocityRpm(String motor) {
    return reading(motor)[1];
  }

  /** From -1 to 1. A motor that gets no duty before {@link #send()} gets 0. */
  public void setDuty(String motor, double duty) {
    duties.put(motor, Math.max(-1.0, Math.min(1.0, duty)));
  }

  /** Answers the simulation's line with the duties that were set. */
  public void send() {
    StringBuilder line = new StringBuilder("{\"motors\": {");
    String comma = "";
    for (Map.Entry<String, Double> duty : duties.entrySet()) {
      line.append(comma).append('"').append(duty.getKey()).append("\": ").append(duty.getValue());
      comma = ", ";
    }
    out.println(line.append("}}"));
    out.flush();
  }

  private double[] reading(String motor) {
    double[] found = motors.get(motor);
    if (found == null) {
      throw new IllegalArgumentException("The simulation has no motor " + motor + ": see simulation.yaml");
    }
    return found;
  }
}
