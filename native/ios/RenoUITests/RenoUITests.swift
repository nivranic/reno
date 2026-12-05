import XCTest

final class RenoUITests: XCTestCase {

    private let checklistId = "22222222-2222-4222-8222-222222222222"
    private let itemId = "33333333-3333-4333-8333-333333333333"

    private var stubBaseURL: String {
        ProcessInfo.processInfo.environment["RENO_UI_BASE_URL"] ?? "http://127.0.0.1:18765"
    }

    override func setUp() {
        super.setUp()
        continueAfterFailure = false
    }

    func testConnectListAndDetail() throws {
        let app = XCUIApplication()
        // 预填服务器地址；RENO_RESET 保证不沿用上次持久化的连接。
        app.launchEnvironment["RENO_BASE_URL"] = "http://127.0.0.1:18765"
        app.launchEnvironment["RENO_RESET"] = "1"
        app.launch()

        // 1) 连接页
        let server = app.textFields["connect.server"]
        XCTAssertTrue(server.waitForExistence(timeout: 30), "connect.server 未出现")

        let token = app.secureTextFields["connect.token"]
        XCTAssertTrue(token.exists, "connect.token 未出现")

        let submit = app.buttons["connect.submit"]
        XCTAssertTrue(submit.exists, "connect.submit 未出现")
        XCTAssertEqual(server.value as? String, "http://127.0.0.1:18765", "预填地址不对")

        attachScreenshot(app, name: "connect")

        // 2) 连 stub，等列表
        submit.tap()

        let row = app.descendants(matching: .any)
            .matching(identifier: "checklist.row.\(checklistId)")
            .firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 45), "清单列表里没有 checklist.row")

        attachScreenshot(app, name: "checklists")

        // 3) 进详情
        row.tap()

        let title = app.staticTexts["detail.title"]
        XCTAssertTrue(title.waitForExistence(timeout: 30), "detail.title 未出现")

        let item = app.descendants(matching: .any)
            .matching(identifier: "detail.item.\(itemId)")
            .firstMatch
        XCTAssertTrue(item.waitForExistence(timeout: 30), "detail.item 未出现")

        attachScreenshot(app, name: "detail")
    }

    func test401ShowsTokenErrorOnConnectPage() throws {
        let app = XCUIApplication()
        app.launchEnvironment["RENO_BASE_URL"] = "http://127.0.0.1:18765"
        app.launchEnvironment["RENO_TOKEN"] = "bad-token"
        app.launchEnvironment["RENO_RESET"] = "1"
        app.launch()

        let submit = app.buttons["connect.submit"]
        XCTAssertTrue(submit.waitForExistence(timeout: 30), "connect.submit 未出现")
        submit.tap()

        let error = app.staticTexts["connect.error"]
        XCTAssertTrue(error.waitForExistence(timeout: 30), "401 没有回到连接页并显示错误")
        XCTAssertEqual(error.label, "令牌无效或未填写")
        XCTAssertTrue(app.textFields["connect.server"].exists, "401 后应留在连接页")
    }

    func testConnectFailureExplainsLocalNetworkPermission() throws {
        let app = XCUIApplication()
        // 未监听的端口快速拒绝，走到 transport 错误分支；不依赖 stub。
        app.launchEnvironment["RENO_BASE_URL"] = "http://127.0.0.1:1"
        app.launchEnvironment["RENO_TOKEN"] = "test-token"
        app.launchEnvironment["RENO_RESET"] = "1"
        app.launch()

        let submit = app.buttons["connect.submit"]
        XCTAssertTrue(submit.waitForExistence(timeout: 30), "connect.submit 未出现")
        submit.tap()

        let error = app.staticTexts["connect.error"]
        XCTAssertTrue(error.waitForExistence(timeout: 30), "连接失败没有回到连接页并显示错误")
        XCTAssertTrue(error.label.contains("本地网络"), "连接失败文案应提示本地网络权限：\(error.label)")
    }

    func test403ShowsServerDetailOnConnectPage() throws {
        let app = XCUIApplication()
        app.launchEnvironment["RENO_BASE_URL"] = "http://127.0.0.1:18765"
        app.launchEnvironment["RENO_TOKEN"] = "readonly-token"
        app.launchEnvironment["RENO_RESET"] = "1"
        app.launch()

        let submit = app.buttons["connect.submit"]
        XCTAssertTrue(submit.waitForExistence(timeout: 30), "connect.submit 未出现")
        submit.tap()

        let error = app.staticTexts["connect.error"]
        XCTAssertTrue(error.waitForExistence(timeout: 30), "403 没有显示服务端 detail")
        XCTAssertEqual(error.label, "当前节点只读")
        XCTAssertTrue(app.textFields["connect.server"].exists, "403 后应留在连接页")
    }

    func testAppendCheckShowsSavedNote() throws {
        let app = XCUIApplication()
        app.launchEnvironment["RENO_BASE_URL"] = stubBaseURL
        app.launchEnvironment["RENO_RESET"] = "1"
        app.launch()

        let submit = app.buttons["connect.submit"]
        XCTAssertTrue(submit.waitForExistence(timeout: 30), "connect.submit 未出现")
        submit.tap()

        // 不依赖 stub 的固定 UUID，便于同一用例连隔离的真实服务。
        let row = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "checklist.row."))
            .firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 45), "清单列表里没有 checklist.row")
        row.tap()

        let title = app.staticTexts["detail.title"]
        XCTAssertTrue(title.waitForExistence(timeout: 30), "detail.title 未出现")

        let record = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "detail.record."))
            .firstMatch
        XCTAssertTrue(record.waitForExistence(timeout: 30), "detail.record 未出现")
        record.tap()

        let note = app.textViews["record.note"]
        XCTAssertTrue(note.waitForExistence(timeout: 30), "record.note 未出现")
        let photoSection = app.descendants(matching: .any)["record.photo.section"]
        XCTAssertTrue(photoSection.waitForExistence(timeout: 10), "record.photo.section 未出现")
        let photoPick = app.descendants(matching: .any)["record.photo.pick"]
        XCTAssertTrue(photoPick.waitForExistence(timeout: 10), "record.photo.pick 未出现")
        XCTAssertFalse(app.buttons["record.photo.camera"].exists, "模拟器不应显示相机入口")
        note.tap()
        note.typeText("iOS 合同样例记录")

        let save = app.buttons["record.submit"]
        XCTAssertTrue(save.waitForExistence(timeout: 30), "record.submit 未出现")
        save.tap()

        let savedNote = app.staticTexts
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "detail.note."))
            .firstMatch
        XCTAssertTrue(savedNote.waitForExistence(timeout: 45), "保存后详情没有回读记录说明")
        XCTAssertTrue(savedNote.label.contains("iOS 合同样例记录"))
    }

    func testAppendCheckWithInjectedPhotoUploadsAndSaves() throws {
        let app = XCUIApplication()
        let baseURL = ProcessInfo.processInfo.environment["RENO_UI_TEST_BASE_URL"] ?? stubBaseURL
        app.launchEnvironment["RENO_BASE_URL"] = baseURL
        app.launchEnvironment["RENO_RESET"] = "1"
        app.launchEnvironment["RENO_UI_TEST_PHOTO"] = "1"
        app.launch()

        let submit = app.buttons["connect.submit"]
        XCTAssertTrue(submit.waitForExistence(timeout: 30), "connect.submit 未出现")
        submit.tap()

        let row = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "checklist.row."))
            .firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 45), "清单列表里没有 checklist.row")
        row.tap()

        let record = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "detail.record."))
            .firstMatch
        XCTAssertTrue(record.waitForExistence(timeout: 30), "detail.record 未出现")
        record.tap()

        let preview = app.descendants(matching: .any)["record.photo.preview"]
        XCTAssertTrue(preview.waitForExistence(timeout: 10), "注入照片后没有 record.photo.preview")

        let note = app.textViews["record.note"]
        XCTAssertTrue(note.waitForExistence(timeout: 30), "record.note 未出现")
        note.tap()
        note.typeText("iOS 照片记录")

        let save = app.buttons["record.submit"]
        XCTAssertTrue(save.waitForExistence(timeout: 30), "record.submit 未出现")
        save.tap()

        let savedNote = app.staticTexts
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "detail.note."))
            .firstMatch
        XCTAssertTrue(savedNote.waitForExistence(timeout: 45), "带照片提交后详情没有回读说明")
        XCTAssertTrue(savedNote.label.contains("iOS 照片记录"))
    }

    func testPhotoUploadFailureQueuesAndRetryUploads() throws {
        let app = XCUIApplication()
        let baseURL = ProcessInfo.processInfo.environment["RENO_UI_TEST_BASE_URL"] ?? stubBaseURL
        app.launchEnvironment["RENO_BASE_URL"] = baseURL
        app.launchEnvironment["RENO_RESET"] = "1"
        app.launchEnvironment["RENO_UI_TEST_PHOTO"] = "1"
        app.launchEnvironment["RENO_UI_TEST_UPLOAD_FAIL"] = "1"
        app.launch()

        let connect = app.buttons["connect.submit"]
        XCTAssertTrue(connect.waitForExistence(timeout: 30), "connect.submit 未出现")
        connect.tap()

        let row = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "checklist.row."))
            .firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 45), "清单列表里没有 checklist.row")
        row.tap()

        let record = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "detail.record."))
            .firstMatch
        XCTAssertTrue(record.waitForExistence(timeout: 30), "detail.record 未出现")
        record.tap()

        let note = app.textViews["record.note"]
        XCTAssertTrue(note.waitForExistence(timeout: 30), "record.note 未出现")
        note.tap()
        note.typeText("照片发件箱记录")
        let save = app.buttons["record.submit"]
        XCTAssertTrue(save.waitForExistence(timeout: 30), "record.submit 未出现")
        save.tap()

        let detailTitle = app.staticTexts["detail.title"]
        XCTAssertTrue(detailTitle.waitForExistence(timeout: 30), "上传失败后没有回到详情页")

        let back = app.navigationBars.buttons.element(boundBy: 0)
        XCTAssertTrue(back.exists, "详情页没有返回按钮")
        back.tap()

        let pending = app.descendants(matching: .any)
            .matching(identifier: "checklists.pending")
            .firstMatch
        XCTAssertTrue(pending.waitForExistence(timeout: 30), "清单页没有显示照片待发送记录")
        XCTAssertTrue(pending.label.contains("含照片"), "待发送横幅没有标出照片，实际：\(pending.label)")

        let retry = app.buttons["checklists.pendingRetry"]
        XCTAssertTrue(retry.exists, "清单页没有重试按钮")
        retry.tap()

        let gone = expectation(for: NSPredicate(format: "exists == false"), evaluatedWith: pending)
        wait(for: [gone], timeout: 45)

        row.tap()
        let savedNote = app.staticTexts
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "detail.note."))
            .firstMatch
        XCTAssertTrue(savedNote.waitForExistence(timeout: 30), "照片重试后详情没有回读说明")
        XCTAssertTrue(savedNote.label.contains("照片发件箱记录"))
    }

    func testPhotoOutboxSurvivesRelaunch() throws {
        let app = XCUIApplication()
        let baseURL = ProcessInfo.processInfo.environment["RENO_UI_TEST_BASE_URL"] ?? stubBaseURL
        app.launchEnvironment["RENO_BASE_URL"] = baseURL
        app.launchEnvironment["RENO_RESET"] = "1"
        app.launchEnvironment["RENO_UI_TEST_PHOTO"] = "1"
        app.launchEnvironment["RENO_UI_TEST_UPLOAD_FAIL"] = "restart"
        app.launch()

        let connect = app.buttons["connect.submit"]
        XCTAssertTrue(connect.waitForExistence(timeout: 30), "connect.submit 未出现")
        connect.tap()

        let row = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "checklist.row."))
            .firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 45), "清单列表里没有 checklist.row")
        row.tap()

        let record = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "detail.record."))
            .firstMatch
        XCTAssertTrue(record.waitForExistence(timeout: 30), "detail.record 未出现")
        record.tap()

        let note = app.textViews["record.note"]
        XCTAssertTrue(note.waitForExistence(timeout: 30), "record.note 未出现")
        note.tap()
        note.typeText("照片重启恢复")
        let save = app.buttons["record.submit"]
        XCTAssertTrue(save.waitForExistence(timeout: 30), "record.submit 未出现")
        save.tap()

        let detailTitle = app.staticTexts["detail.title"]
        XCTAssertTrue(detailTitle.waitForExistence(timeout: 30), "上传失败后没有回到详情页")
        let back = app.navigationBars.buttons.element(boundBy: 0)
        XCTAssertTrue(back.exists, "详情页没有返回按钮")
        back.tap()

        let pending = app.descendants(matching: .any)
            .matching(identifier: "checklists.pending")
            .firstMatch
        XCTAssertTrue(pending.waitForExistence(timeout: 30), "清单页没有显示照片待发送记录")
        XCTAssertTrue(pending.label.contains("含照片"), "待发送横幅没有标出照片，实际：\(pending.label)")

        app.terminate()
        app.launchEnvironment["RENO_RESET"] = "0"
        app.launch()

        let reconnect = app.buttons["connect.submit"]
        XCTAssertTrue(reconnect.waitForExistence(timeout: 30), "重启后没有回到连接页")
        reconnect.tap()

        let restoredRow = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "checklist.row."))
            .firstMatch
        XCTAssertTrue(restoredRow.waitForExistence(timeout: 45), "重启后清单列表没有加载")

        let pendingAfterRelaunch = app.descendants(matching: .any)
            .matching(identifier: "checklists.pending")
            .firstMatch
        let cleared = expectation(
            for: NSPredicate(format: "exists == false"),
            evaluatedWith: pendingAfterRelaunch
        )
        wait(for: [cleared], timeout: 45)

        restoredRow.tap()
        let savedNote = app.staticTexts
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "detail.note."))
            .firstMatch
        XCTAssertTrue(savedNote.waitForExistence(timeout: 30), "重启恢复后详情没有回读说明")
        XCTAssertTrue(savedNote.label.contains("照片重启恢复"))
    }

    func testPhotoOutboxSurvivesKillDuringUpload() throws {
        let app = XCUIApplication()
        let baseURL = ProcessInfo.processInfo.environment["RENO_UI_TEST_BASE_URL"] ?? stubBaseURL
        app.launchEnvironment["RENO_BASE_URL"] = baseURL
        app.launchEnvironment["RENO_RESET"] = "1"
        app.launchEnvironment["RENO_UI_TEST_PHOTO"] = "1"
        app.launchEnvironment["RENO_UI_TEST_UPLOAD_DELAY"] = "6"
        app.launch()

        let connect = app.buttons["connect.submit"]
        XCTAssertTrue(connect.waitForExistence(timeout: 30), "connect.submit 未出现")
        connect.tap()

        let row = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "checklist.row."))
            .firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 45), "清单列表里没有 checklist.row")
        row.tap()

        let record = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "detail.record."))
            .firstMatch
        XCTAssertTrue(record.waitForExistence(timeout: 30), "detail.record 未出现")
        record.tap()

        let preview = app.descendants(matching: .any)["record.photo.preview"]
        XCTAssertTrue(preview.waitForExistence(timeout: 10), "注入照片后没有 record.photo.preview")
        let note = app.textViews["record.note"]
        XCTAssertTrue(note.waitForExistence(timeout: 30), "record.note 未出现")
        note.tap()
        note.typeText("上传途中重启")
        let save = app.buttons["record.submit"]
        XCTAssertTrue(save.waitForExistence(timeout: 30), "record.submit 未出现")
        save.tap()

        // 上传被 stub 延迟 6 秒；留 1 秒让照片和队列先落盘，再杀进程。
        Thread.sleep(forTimeInterval: 1.0)
        app.terminate()

        app.launchEnvironment["RENO_RESET"] = "0"
        app.launchEnvironment["RENO_UI_TEST_UPLOAD_DELAY"] = "0"
        app.launch()

        let reconnect = app.buttons["connect.submit"]
        XCTAssertTrue(reconnect.waitForExistence(timeout: 30), "重启后没有回到连接页")
        reconnect.tap()

        let restoredRow = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "checklist.row."))
            .firstMatch
        XCTAssertTrue(restoredRow.waitForExistence(timeout: 45), "重启后清单列表没有加载")
        restoredRow.tap()

        let savedNote = app.staticTexts
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "detail.note."))
            .firstMatch
        XCTAssertTrue(savedNote.waitForExistence(timeout: 30), "上传途中重启后详情没有回读说明")
        XCTAssertTrue(savedNote.label.contains("上传途中重启"))
    }

    func testDraftSurvivesKillBeforeSubmit() throws {
        let app = XCUIApplication()
        let baseURL = ProcessInfo.processInfo.environment["RENO_UI_TEST_BASE_URL"] ?? stubBaseURL
        app.launchEnvironment["RENO_BASE_URL"] = baseURL
        app.launchEnvironment["RENO_RESET"] = "1"
        app.launchEnvironment["RENO_UI_TEST_PHOTO"] = "1"
        app.launch()

        let connect = app.buttons["connect.submit"]
        XCTAssertTrue(connect.waitForExistence(timeout: 30), "connect.submit 未出现")
        connect.tap()

        let row = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "checklist.row."))
            .firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 45), "清单列表里没有 checklist.row")
        row.tap()

        let record = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "detail.record."))
            .firstMatch
        XCTAssertTrue(record.waitForExistence(timeout: 30), "detail.record 未出现")
        record.tap()

        let preview = app.descendants(matching: .any)["record.photo.preview"]
        XCTAssertTrue(preview.waitForExistence(timeout: 10), "注入照片后没有 record.photo.preview")
        let note = app.textViews["record.note"]
        XCTAssertTrue(note.waitForExistence(timeout: 30), "record.note 未出现")
        note.tap()
        note.typeText("未提交草稿")
        Thread.sleep(forTimeInterval: 0.5)
        app.terminate()

        app.launchEnvironment["RENO_RESET"] = "0"
        app.launch()

        let reconnect = app.buttons["connect.submit"]
        XCTAssertTrue(reconnect.waitForExistence(timeout: 30), "重启后没有回到连接页")
        reconnect.tap()

        let restoredRow = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "checklist.row."))
            .firstMatch
        XCTAssertTrue(restoredRow.waitForExistence(timeout: 45), "重启后清单列表没有加载")
        restoredRow.tap()

        let restoredRecord = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "detail.record."))
            .firstMatch
        XCTAssertTrue(restoredRecord.waitForExistence(timeout: 30), "重启后 detail.record 未出现")
        restoredRecord.tap()

        let restoredNote = app.textViews["record.note"]
        XCTAssertTrue(restoredNote.waitForExistence(timeout: 30), "重启后 record.note 未出现")
        XCTAssertTrue(
            (restoredNote.value as? String)?.contains("未提交草稿") == true,
            "重启后草稿说明没有恢复，实际：\(String(describing: restoredNote.value))"
        )
        let restoredPreview = app.descendants(matching: .any)["record.photo.preview"]
        XCTAssertTrue(restoredPreview.waitForExistence(timeout: 10), "重启后草稿照片没有恢复")
    }

    func testClearLocalDraftsFromMenu() throws {
        let app = XCUIApplication()
        let baseURL = ProcessInfo.processInfo.environment["RENO_UI_TEST_BASE_URL"] ?? stubBaseURL
        app.launchEnvironment["RENO_BASE_URL"] = baseURL
        app.launchEnvironment["RENO_RESET"] = "1"
        app.launch()

        let connect = app.buttons["connect.submit"]
        XCTAssertTrue(connect.waitForExistence(timeout: 30), "connect.submit 未出现")
        connect.tap()

        let row = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "checklist.row."))
            .firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 45), "清单列表里没有 checklist.row")
        row.tap()

        let record = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "detail.record."))
            .firstMatch
        XCTAssertTrue(record.waitForExistence(timeout: 30), "detail.record 未出现")
        record.tap()

        let note = app.textViews["record.note"]
        XCTAssertTrue(note.waitForExistence(timeout: 30), "record.note 未出现")
        note.tap()
        note.typeText("待清空草稿")
        Thread.sleep(forTimeInterval: 0.8)
        app.terminate()

        app.launchEnvironment["RENO_RESET"] = "0"
        app.launch()
        let reconnect = app.buttons["connect.submit"]
        XCTAssertTrue(reconnect.waitForExistence(timeout: 30), "重启后没有回到连接页")
        reconnect.tap()

        let restoredRow = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "checklist.row."))
            .firstMatch
        XCTAssertTrue(restoredRow.waitForExistence(timeout: 45), "重启后清单列表没有加载")
        let more = app.buttons["checklists.more"]
        XCTAssertTrue(more.waitForExistence(timeout: 10), "清单页没有更多菜单")
        more.tap()
        let review = app.buttons["checklists.drafts"]
        XCTAssertTrue(review.waitForExistence(timeout: 5), "更多菜单没有查看草稿")
        review.tap()
        let draftRow = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "drafts.item."))
            .firstMatch
        XCTAssertTrue(draftRow.waitForExistence(timeout: 10), "草稿列表没有条目")
        XCTAssertTrue(
            app.staticTexts["待清空草稿"].waitForExistence(timeout: 5),
            "草稿列表没有显示说明摘要"
        )
        app.buttons["drafts.close"].tap()

        more.tap()
        let clear = app.buttons["checklists.clearDrafts"]
        XCTAssertTrue(clear.waitForExistence(timeout: 5), "更多菜单没有清空草稿")
        clear.tap()
        let confirm = app.buttons["清空本机草稿"]
        XCTAssertTrue(confirm.waitForExistence(timeout: 5), "没有出现清空草稿确认")
        confirm.tap()

        restoredRow.tap()
        let restoredRecord = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH %@", "detail.record."))
            .firstMatch
        XCTAssertTrue(restoredRecord.waitForExistence(timeout: 30), "清空后 detail.record 未出现")
        restoredRecord.tap()
        let clearedNote = app.textViews["record.note"]
        XCTAssertTrue(clearedNote.waitForExistence(timeout: 30), "清空后 record.note 未出现")
        XCTAssertFalse(
            (clearedNote.value as? String)?.contains("待清空草稿") == true,
            "清空草稿后说明仍被恢复，实际：\(String(describing: clearedNote.value))"
        )
    }

    func testAppendConflictShowsCurrentRevisionAndBlocksSubmit() throws {
        let app = XCUIApplication()
        app.launchEnvironment["RENO_BASE_URL"] = "http://127.0.0.1:18765"
        app.launchEnvironment["RENO_RESET"] = "1"
        app.launch()

        let connect = app.buttons["connect.submit"]
        XCTAssertTrue(connect.waitForExistence(timeout: 30), "connect.submit 未出现")
        connect.tap()

        let row = app.descendants(matching: .any)
            .matching(identifier: "checklist.row.\(checklistId)")
            .firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 45), "清单列表里没有 checklist.row")
        row.tap()

        let record = app.descendants(matching: .any).matching(identifier: "detail.record.\(itemId)").firstMatch
        XCTAssertTrue(record.waitForExistence(timeout: 30), "detail.record 未出现")
        record.tap()

        let note = app.textViews["record.note"]
        XCTAssertTrue(note.waitForExistence(timeout: 30), "record.note 未出现")
        note.tap()
        note.typeText("conflict")

        let save = app.buttons["record.submit"]
        XCTAssertTrue(save.waitForExistence(timeout: 30), "record.submit 未出现")
        save.tap()

        let error = app.staticTexts["record.error"]
        XCTAssertTrue(error.waitForExistence(timeout: 30), "409 后没有显示 record.error")
        XCTAssertTrue(error.label.contains("版本 1"), "冲突提示没有当前版本，实际：\(error.label)")
        XCTAssertFalse(save.isEnabled, "冲突后提交按钮应被禁用，避免用旧版本覆盖")
        let refresh = app.buttons["record.refresh"]
        XCTAssertTrue(refresh.waitForExistence(timeout: 5), "冲突后没有重新读取版本按钮")
        refresh.tap()
        let enabled = NSPredicate(format: "isEnabled == true")
        expectation(for: enabled, evaluatedWith: save)
        waitForExpectations(timeout: 15)
        XCTAssertFalse(app.staticTexts["record.error"].exists, "重新读取后仍显示旧冲突错误")

        let cancel = app.buttons["取消"]
        XCTAssertTrue(cancel.waitForExistence(timeout: 10), "记录表单没有取消按钮")
        cancel.tap()

        let detailTitle = app.staticTexts["detail.title"]
        XCTAssertTrue(detailTitle.waitForExistence(timeout: 10), "取消后没有回到详情页")
        let back = app.navigationBars.buttons.element(boundBy: 0)
        XCTAssertTrue(back.exists, "详情页没有返回按钮")
        back.tap()

        let failed = app.descendants(matching: .any)
            .matching(identifier: "checklists.failed")
            .firstMatch
        XCTAssertTrue(failed.waitForExistence(timeout: 30), "清单页没有显示发送失败记录")
        let review = app.buttons["checklists.failedReview"]
        XCTAssertTrue(review.exists, "清单页没有查看失败记录按钮")
        review.tap()

        let outboxTitle = app.navigationBars["待发送记录"]
        XCTAssertTrue(outboxTitle.waitForExistence(timeout: 10), "发件箱没有打开")
        let outboxItem = app.descendants(matching: .any)
            .matching(NSPredicate(format: "identifier BEGINSWITH 'outbox.item.'"))
            .firstMatch
        XCTAssertTrue(
            outboxItem.waitForExistence(timeout: 10),
            "发件箱没有条目；可见文字：\(app.staticTexts.allElementsBoundByIndex.map(\.label))"
        )
        XCTAssertTrue(outboxItem.label.contains("conflict"), "发件箱条目没有保留说明，实际：\(outboxItem.label)")
        let receipt = app.buttons["查询回执"]
        XCTAssertTrue(receipt.waitForExistence(timeout: 5), "发件箱没有查询回执按钮")
        receipt.tap()
        let receiptResult = app.staticTexts
            .matching(NSPredicate(format: "label CONTAINS '尚未查到回执'"))
            .firstMatch
        XCTAssertTrue(receiptResult.waitForExistence(timeout: 10), "查询回执后没有结果文字")
        XCTAssertTrue(
            receiptResult.label.contains("尚未查到回执"),
            "未知操作应提示尚未查到回执，实际：\(receiptResult.label)"
        )
        let retry = app.buttons["outbox.retryFailed"]
        XCTAssertTrue(retry.waitForExistence(timeout: 5), "发件箱没有手动重试按钮")
        retry.tap()
        XCTAssertTrue(outboxItem.waitForExistence(timeout: 10), "重试仍返回 409 时失败项应保留")
        XCTAssertTrue(retry.waitForExistence(timeout: 10), "再次失败后应重新显示重试按钮")
        let clear = app.buttons["outbox.clearFailed"]
        XCTAssertTrue(clear.waitForExistence(timeout: 5), "发件箱没有清空失败项按钮")
        clear.tap()
        let confirm = app.buttons["删除 1 条失败记录"]
        XCTAssertTrue(confirm.waitForExistence(timeout: 5), "没有出现删除失败项确认")
        confirm.tap()
        XCTAssertFalse(outboxItem.waitForExistence(timeout: 3), "清空失败项后条目仍在")
        XCTAssertTrue(app.staticTexts["发件箱是空的"].waitForExistence(timeout: 5), "清空后没有空状态")
        let close = app.buttons["outbox.close"]
        XCTAssertTrue(close.exists, "发件箱没有关闭按钮")
        close.tap()
    }

    func testRetryableFailureShowsOutboxBanner() throws {
        let app = XCUIApplication()
        app.launchEnvironment["RENO_BASE_URL"] = "http://127.0.0.1:18765"
        app.launchEnvironment["RENO_RESET"] = "1"
        app.launch()

        let connect = app.buttons["connect.submit"]
        XCTAssertTrue(connect.waitForExistence(timeout: 30), "connect.submit 未出现")
        connect.tap()

        let row = app.descendants(matching: .any)
            .matching(identifier: "checklist.row.\(checklistId)")
            .firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 45), "清单列表里没有 checklist.row")
        row.tap()

        let record = app.descendants(matching: .any).matching(identifier: "detail.record.\(itemId)").firstMatch
        XCTAssertTrue(record.waitForExistence(timeout: 30), "detail.record 未出现")
        record.tap()

        let note = app.textViews["record.note"]
        XCTAssertTrue(note.waitForExistence(timeout: 30), "record.note 未出现")
        note.tap()
        note.typeText("queue")

        let save = app.buttons["record.submit"]
        XCTAssertTrue(save.waitForExistence(timeout: 30), "record.submit 未出现")
        save.tap()

        let error = app.staticTexts["record.error"]
        XCTAssertTrue(error.waitForExistence(timeout: 30), "503 后没有显示 record.error")
        XCTAssertTrue(error.label.contains("发件箱"), "503 后没有提示本机发件箱，实际：\(error.label)")

        let cancel = app.buttons["取消"]
        XCTAssertTrue(cancel.waitForExistence(timeout: 10), "记录表单没有取消按钮")
        cancel.tap()

        let detailTitle = app.staticTexts["detail.title"]
        XCTAssertTrue(detailTitle.waitForExistence(timeout: 10), "取消后没有回到详情页")
        let back = app.navigationBars.buttons.element(boundBy: 0)
        XCTAssertTrue(back.exists, "详情页没有返回按钮")
        back.tap()

        let pending = app.descendants(matching: .any)
            .matching(identifier: "checklists.pending")
            .firstMatch
        XCTAssertTrue(pending.waitForExistence(timeout: 30), "清单页没有显示待发送记录")
        XCTAssertTrue(app.buttons["checklists.pendingRetry"].exists, "清单页没有重试按钮")
    }

    func testReceiptLookupConfirmsAppliedOperationAndAllowsRemoving() throws {
        let app = XCUIApplication()
        app.launchEnvironment["RENO_BASE_URL"] = "http://127.0.0.1:18765"
        app.launchEnvironment["RENO_RESET"] = "1"
        app.launch()

        let connect = app.buttons["connect.submit"]
        XCTAssertTrue(connect.waitForExistence(timeout: 30), "connect.submit 未出现")
        connect.tap()

        let row = app.descendants(matching: .any)
            .matching(identifier: "checklist.row.\(checklistId)")
            .firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 45), "清单列表里没有 checklist.row")
        row.tap()

        let record = app.descendants(matching: .any).matching(identifier: "detail.record.\(itemId)").firstMatch
        XCTAssertTrue(record.waitForExistence(timeout: 30), "detail.record 未出现")
        record.tap()

        let note = app.textViews["record.note"]
        XCTAssertTrue(note.waitForExistence(timeout: 30), "record.note 未出现")
        note.tap()
        note.typeText("receipt-after-queue")

        let save = app.buttons["record.submit"]
        XCTAssertTrue(save.waitForExistence(timeout: 30), "record.submit 未出现")
        save.tap()

        let error = app.staticTexts["record.error"]
        XCTAssertTrue(error.waitForExistence(timeout: 30), "503 后没有显示 record.error")
        XCTAssertTrue(error.label.contains("发件箱"), "503 后没有提示本机发件箱，实际：\(error.label)")

        let cancel = app.buttons["取消"]
        XCTAssertTrue(cancel.waitForExistence(timeout: 10), "记录表单没有取消按钮")
        cancel.tap()

        let back = app.navigationBars.buttons.element(boundBy: 0)
        XCTAssertTrue(back.waitForExistence(timeout: 10), "详情页没有返回按钮")
        back.tap()

        let pending = app.descendants(matching: .any)
            .matching(identifier: "checklists.pending")
            .firstMatch
        XCTAssertTrue(pending.waitForExistence(timeout: 30), "清单页没有显示待发送记录")
        let review = app.buttons["checklists.pendingReview"]
        XCTAssertTrue(review.waitForExistence(timeout: 5), "待发送 banner 没有查看按钮")
        review.tap()

        let outboxTitle = app.navigationBars["待发送记录"]
        XCTAssertTrue(outboxTitle.waitForExistence(timeout: 10), "发件箱没有打开")
        let query = app.buttons["查询回执"]
        XCTAssertTrue(query.waitForExistence(timeout: 5), "发件箱没有查询回执按钮")
        query.tap()

        let applied = app.staticTexts
            .matching(NSPredicate(format: "label CONTAINS '服务器已有回执'"))
            .firstMatch
        XCTAssertTrue(applied.waitForExistence(timeout: 10), "查询回执后没有确认文字")
        let remove = app.buttons["删除本机记录"]
        XCTAssertTrue(remove.waitForExistence(timeout: 5), "有回执后没有删除本机记录按钮")
        remove.tap()
        XCTAssertTrue(app.staticTexts["发件箱是空的"].waitForExistence(timeout: 5), "删除后发件箱不是空的")
        app.buttons["outbox.close"].tap()
    }

    private func attachScreenshot(_ app: XCUIApplication, name: String) {
        let attachment = XCTAttachment(screenshot: app.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }
}
