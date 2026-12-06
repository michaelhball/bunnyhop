// An error for a button whose tab, window, or session no longer exists. The phone offers to pick the target again.
const missing = message => Object.assign(Error(message), {missing: true});

function run(argv) {
    ObjC.import("Foundation");
    const input = $.NSFileHandle.fileHandleWithStandardInput;
    const output = $.NSFileHandle.fileHandleWithStandardOutput;
    let pending = "";
    while (true) {
        const chunk = input.availableData;
        if (chunk.length === 0) return;
        pending += ObjC.unwrap($.NSString.alloc.initWithDataEncoding(chunk, $.NSUTF8StringEncoding));
        let end;
        while ((end = pending.indexOf("\n")) >= 0) {
            let result;
            try {
                result = handleRequest(JSON.parse(pending.slice(0, end)));
            } catch (error) {
                result = {error: error.message};
                // The button's tab, window, or session no longer exists, so the phone offers to pick it again.
                if (error.missing) result.missing = true;
            }
            pending = pending.slice(end + 1);
            const line = $(JSON.stringify(result) + "\n").dataUsingEncoding($.NSUTF8StringEncoding);
            output.writeData(line);
        }
    }
}
