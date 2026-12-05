import SwiftUI

struct ConnectView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            Text("reno")
                .font(.largeTitle.bold())
            Text("只读客户端 · 0.1")
                .font(.subheadline)
                .foregroundStyle(.secondary)

            VStack(alignment: .leading, spacing: 8) {
                Text("服务器地址")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                TextField("http://127.0.0.1:8765", text: $model.baseURLText)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .keyboardType(.URL)
                    .textFieldStyle(.roundedBorder)
                    .accessibilityIdentifier("connect.server")
            }

            VStack(alignment: .leading, spacing: 8) {
                Text("令牌（可留空）")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                SecureField("X-Reno-Token", text: $model.tokenText)
                    .textFieldStyle(.roundedBorder)
                    .accessibilityIdentifier("connect.token")
            }

            if let error = model.connectError {
                Text(error)
                    .font(.footnote)
                    .foregroundStyle(.red)
                    .accessibilityIdentifier("connect.error")
            }

            Button {
                Task { await model.connect() }
            } label: {
                HStack {
                    if model.connecting { ProgressView() }
                    Text(model.connecting ? "连接中…" : "连接")
                }
                .frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent)
            .disabled(model.connecting)
            .accessibilityIdentifier("connect.submit")

            Spacer()
        }
        .padding(24)
    }
}

#Preview {
    ConnectView().environmentObject(AppModel())
}
