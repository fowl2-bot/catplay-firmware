// Experimental EC A.8 analysis model; invoke with -readOnly.
// Related-chip documentation supports the hypothesis, not a verified MEC5085 map.
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import ghidra.program.model.mem.MemoryBlock;
import ghidra.program.model.lang.Register;
import ghidra.app.decompiler.*;
import java.math.BigInteger;
public class RamModelSummary extends GhidraScript {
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
        MemoryBlock ram=currentProgram.getMemory().createUninitializedBlock("candidate_DCCM",toAddr(0x800000),0x4000,false);
        ram.setRead(true); ram.setWrite(true); ram.setExecute(false);
        Register gp=currentProgram.getRegister("gp");
        println("MODEL gp_register="+gp+" bytes="+ram.getSize());
        if(gp!=null) currentProgram.getProgramContext().setValue(gp,toAddr(0),toAddr(0x3ffff),BigInteger.valueOf(0x800164));
        for(long off:new long[]{0x5084,0xb970}){
            Address a=toAddr(off);
            disassemble(a);
            if(currentProgram.getFunctionManager().getFunctionAt(a)==null) createFunction(a,null);
        }
        analyzeChanges(currentProgram);
        DecompInterface dec=new DecompInterface();
        try {
            dec.openProgram(currentProgram);
            for(long off:new long[]{0x5084,0xb970}) {
                Function f=currentProgram.getFunctionManager().getFunctionAt(toAddr(off));
                DecompileResults r=dec.decompileFunction(f,20,monitor);
                println("MODEL function="+f.getEntryPoint()+" success="+r.decompileCompleted());
                if(r.decompileCompleted()){
                    String c=r.getDecompiledFunction().getC();
                    println("MODEL unresolved_gp="+c.contains("unaff_gp")+" unresolved_r2="+c.contains("extraout_r2")+" indirect_call="+c.contains("code *"));
                }
            }
        } finally {dec.dispose();}
    }
}
