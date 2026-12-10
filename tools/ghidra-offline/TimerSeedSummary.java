// Offline EC A.8 analysis database only. Invoke with -readOnly.
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.FunctionManager;
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
public class TimerSeedSummary extends GhidraScript {
    // Ghidra does not expose analyzeHeadless options to scripts. Fail closed unless the
    // JVM command line (which carries the headless arguments) contains -readOnly.
    private void requireReadOnlyHeadless() {
        String command = System.getProperty("sun.java.command", "");
        for (String token : command.trim().split("\\s+")) {
            if (token.equals("-readOnly")) return;
        }
        throw new IllegalStateException("Refusing to run: start analyzeHeadless with -readOnly");
    }
    public void run() throws Exception {
        requireReadOnlyHeadless();
        FunctionManager fm=currentProgram.getFunctionManager();
        println("SEED_SUMMARY before="+fm.getFunctionCount());
        for(long offset:new long[]{0x5084,0xb970}) {
            Address a=toAddr(offset);
            Function f=fm.getFunctionContaining(a);
            if(f==null) {
                disassemble(a);
                f=createFunction(a,null);
            }
            println("SEED_SUMMARY offset="+a+" function="+(f==null?"none":f.getEntryPoint()));
        }
        analyzeChanges(currentProgram);
        println("SEED_SUMMARY after="+fm.getFunctionCount());
        DecompInterface dec=new DecompInterface();
        try {
            dec.openProgram(currentProgram);
            for(long offset:new long[]{0x5084,0xb970}) {
                Function f=fm.getFunctionAt(toAddr(offset));
                if(f==null) continue;
                DecompileResults r=dec.decompileFunction(f,20,monitor);
                println("SEED_SUMMARY function="+f.getEntryPoint()+" bytes="+f.getBody().getNumAddresses()+" decompiled="+r.decompileCompleted());
            }
        } finally {dec.dispose();}
    }
}
