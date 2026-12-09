// Read-only summary of a Ghidra program; run after import/analysis.
import ghidra.app.script.GhidraScript;

public class ProgramSummary extends GhidraScript {
    public void run() throws Exception {
        println("SUMMARY language=" + currentProgram.getLanguageID());
        println("SUMMARY image_base=" + currentProgram.getImageBase());
        println("SUMMARY functions=" + currentProgram.getFunctionManager().getFunctionCount());
        println("SUMMARY instructions=" + currentProgram.getListing().getNumInstructions());
        println("SUMMARY defined_data=" + currentProgram.getListing().getNumDefinedData());
        println("SUMMARY bytes=" + currentProgram.getMemory().getSize());
    }
}
