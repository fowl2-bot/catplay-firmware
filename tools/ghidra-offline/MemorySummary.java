// Read-only report of the imported program's modeled memory.
import ghidra.app.script.GhidraScript;
import ghidra.program.model.mem.MemoryBlock;
public class MemorySummary extends GhidraScript {
    public void run() throws Exception {
        for (MemoryBlock block : currentProgram.getMemory().getBlocks()) {
            println("BLOCK "+block.getName()+" "+block.getStart()+" "+block.getEnd()+" size="+block.getSize()+" initialized="+block.isInitialized()+" read="+block.isRead()+" write="+block.isWrite()+" execute="+block.isExecute());
        }
    }
}
