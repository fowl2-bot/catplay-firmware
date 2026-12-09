// Count automatically defined strings with references; not a control-path proof.
import ghidra.app.script.GhidraScript;
import ghidra.program.model.listing.Data;
import ghidra.program.model.listing.DataIterator;
import ghidra.program.model.symbol.ReferenceIterator;
public class StringReferenceSummary extends GhidraScript {
    public void run() throws Exception {
        DataIterator items = currentProgram.getListing().getDefinedData(true);
        int strings = 0, referenced = 0, share = 0, shareReferenced = 0;
        while (items.hasNext() && !monitor.isCancelled()) {
            Data item = items.next();
            Object value = item.getValue();
            if (!(value instanceof String)) continue;
            strings++;
            ReferenceIterator refs = currentProgram.getReferenceManager().getReferencesTo(item.getAddress());
            boolean hasRefs = refs.hasNext();
            if (hasRefs) referenced++;
            if (((String)value).toUpperCase(java.util.Locale.ROOT).contains("USB_SHARE")) {
                share++;
                if (hasRefs) shareReferenced++;
            }
        }
        println("STRING_SUMMARY strings="+strings+" referenced="+referenced+" usb_share="+share+" usb_share_referenced="+shareReferenced);
    }
}
