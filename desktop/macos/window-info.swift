import Cocoa
import CoreGraphics
guard let app=NSWorkspace.shared.frontmostApplication else {exit(1)}
let windows=CGWindowListCopyWindowInfo([.optionOnScreenOnly,.excludeDesktopElements],kCGNullWindowID) as? [[String:Any]] ?? []
guard let window=windows.first(where:{($0[kCGWindowOwnerPID as String] as? Int32)==app.processIdentifier && ($0[kCGWindowLayer as String] as? Int)==0 && ($0[kCGWindowBounds as String] as? [String:Any]) != nil}),let id=window[kCGWindowNumber as String] as? Int else {exit(2)}
let result:[String:Any]=["window_id":id,"application":app.localizedName ?? "Mac app","title":window[kCGWindowName as String] as? String ?? ""]
let data=try JSONSerialization.data(withJSONObject:result)
FileHandle.standardOutput.write(data)
