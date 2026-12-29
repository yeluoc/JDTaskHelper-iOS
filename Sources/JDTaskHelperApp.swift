import SwiftUI
import UIKit
import BackgroundTasks

final class AppDelegate: NSObject, UIApplicationDelegate {
    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        BGTaskScheduler.shared.register(forTaskWithIdentifier: kBGTaskID, using: nil) { task in
            if let refresh = task as? BGAppRefreshTask {
                AppModel.shared.handleBackgroundRefresh(refresh)
            } else {
                task.setTaskCompleted(success: false)
            }
        }
        return true
    }
}

@main
struct JDTaskHelperApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) var appDelegate
    @StateObject private var model = AppModel.shared
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(model)
                .onAppear { model.setup() }
                .onChange(of: scenePhase) { phase in
                    if phase == .background { model.didEnterBackground() }
                }
        }
    }
}