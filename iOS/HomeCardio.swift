import Core
import HealthKit

/// Cardio at home counts the day: reads the watch's indoor walks and runs from Apple Health (`CommitmentRules.homeCardioDays`).
@MainActor
enum HomeCardio {
    private static let health = HKHealthStore()
    private static var observer: HKObserverQuery?
    /// UI tests and samples show fixed days, and the sheet would cover the screen.
    private static var isOff: Bool {
        !HKHealthStore.isHealthDataAvailable() || CommandLine.arguments.contains { $0 == "-uiTest" || $0 == "-commitmentSample" }
    }

    /// From the App's init: a new workout wakes the app in the background, where no view exists, and must lift the block.
    static func start() {
        guard !isOff else { return }
        // Again replaces the query: one started before access was asked stops with an error.
        if let observer { health.stop(observer) }
        let query = HKObserverQuery(sampleType: HKObjectType.workoutType(), predicate: nil) { @Sendable _, completion, error in
            nonisolated(unsafe) let done = completion
            let failed = error != nil
            Task { @MainActor in
                if !failed { await check() }
                done()
            }
        }
        observer = query
        health.execute(query)
        health.enableBackgroundDelivery(for: HKObjectType.workoutType(), frequency: .immediate) { _, _ in }
    }

    /// On every activation: asks for the workouts (the sheet shows only the first time), observes and checks.
    static func open() async {
        guard !isOff else { return }
        try? await health.requestAuthorization(toShare: [], read: [HKObjectType.workoutType()])
        start()
        await check()
    }

    /// Yesterday too: the watch may sync late. With the iPhone locked Health can't be read, and the next call does it.
    private static func check() async {
        let calendar = Calendar.current
        guard let since = calendar.date(byAdding: .day, value: -1, to: calendar.startOfDay(for: .now)) else { return }
        let query = HKSampleQueryDescriptor(
            predicates: [.workout(HKQuery.predicateForSamples(withStart: since, end: nil, options: .strictStartDate))],
            sortDescriptors: [])
        guard let workouts = try? await query.result(for: health) else { return }
        let own = Bundle.main.bundleIdentifier ?? ""
        let days = CommitmentRules.homeCardioDays(workouts.map { workout in
            HealthWorkout(
                isWalkOrRun: workout.workoutActivityType == .walking || workout.workoutActivityType == .running,
                isIndoor: workout.metadata?[HKMetadataKeyIndoorWorkout] as? Bool == true,
                isTyped: workout.metadata?[HKMetadataKeyWasUserEntered] as? Bool == true,
                isFromWatch: workout.sourceRevision.productType?.hasPrefix("Watch") == true,
                isOwn: workout.sourceRevision.source.bundleIdentifier.hasPrefix(own),
                start: workout.startDate, duration: workout.duration)
        })
        let store = CommitmentStore.shared
        for day in days.sorted() where (store.days[day]?.proof ?? .none) < .homeCardio {
            store.record(.homeCardio, on: day, at: .now)
            // Lifts the block before the system suspends the app again.
            WakeShared.refresh()
        }
    }
}
