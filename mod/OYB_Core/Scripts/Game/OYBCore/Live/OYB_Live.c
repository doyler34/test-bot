// Messages and restart warnings sent from the panel while a game is running.
// The panel writes $profile:OYB_Core/live.json:
//   { "messageId": 3, "title": "Admins", "text": "...", "restartId": 2, "restartAt": 1796000000 }
// The server reads it every few seconds. A new messageId pops the text up on
// every player's screen once. restartAt (Unix time) gives everyone a warning 10,
// 5 and 1 minute before; 0 means no restart is coming. The panel does the
// restart itself.
class OYB_Live
{
	protected static const string FILE = "$profile:OYB_Core/live.json";
	protected static const int CHECK_MS = 5000;
	protected static const int SHOW_SECONDS = 15;

	protected static ref OYB_Live s_Instance;

	protected int m_iMessageId;
	protected int m_iRestartId;
	protected int m_iRestartAt;
	protected ref array<int> m_aWarned = {};

	static OYB_Live Get()
	{
		if (!s_Instance)
			s_Instance = new OYB_Live();

		return s_Instance;
	}

	void Start()
	{
		// Anything already in the file when the game starts is old news.
		m_iMessageId = 0;
		Read(true);
		ScriptCallQueue queue = GetGame().GetCallqueue();
		queue.Remove(Check);
		queue.CallLater(Check, CHECK_MS, true);
		Print("OYB_CORE live: watching for panel messages and restart warnings");
	}

	protected void Check()
	{
		Read(false);

		if (m_iRestartAt <= 0)
			return;

		int left = m_iRestartAt - System.GetUnixTime();
		if (left <= 0)
			return;

		// One warning per mark passed, saying the real time left, so a restart set
		// a few minutes out doesn't fire every mark at once.
		bool due;
		foreach (int minutes : {10, 5, 1})
		{
			if (left <= minutes * 60 && !m_aWarned.Contains(minutes))
			{
				m_aWarned.Insert(minutes);
				due = true;
			}
		}
		if (!due)
			return;

		int minutesLeft = Math.Ceil(left / 60.0);
		string when = "1 minute";
		if (minutesLeft > 1)
			when = string.Format("%1 minutes", minutesLeft);
		ToEveryone(string.Format("The server restarts in %1. Get somewhere safe.", when), "Restart");
		PrintFormat("OYB_CORE live: restart warning, %1 to go", when);
	}

	protected void Read(bool quiet)
	{
		bool exists;
		string text;
		if (!OYB_VehicleSettings.ReadFile(FILE, exists, text) || !exists || text.Trim().IsEmpty())
			return;

		JsonLoadContext context = new JsonLoadContext();
		if (!context.LoadFromString(text))
			return;

		int messageId, restartId, restartAt;
		string title, message;
		context.ReadValue("messageId", messageId);
		context.ReadValue("title", title);
		context.ReadValue("text", message);
		context.ReadValue("restartId", restartId);
		context.ReadValue("restartAt", restartAt);

		if (restartId != m_iRestartId)
		{
			m_iRestartId = restartId;
			m_aWarned.Clear();
		}
		m_iRestartAt = restartAt;

		if (messageId == m_iMessageId)
			return;

		m_iMessageId = messageId;
		if (quiet || message.Trim().IsEmpty())
			return;

		if (title.Trim().IsEmpty())
			title = "Admins";
		ToEveryone(message, title);
		PrintFormat("OYB_CORE live: message %1 sent to everyone: %2", messageId, message);
	}

	protected void ToEveryone(string text, string title)
	{
		PlayerManager players = GetGame().GetPlayerManager();
		array<int> ids = {};
		players.GetPlayers(ids);
		foreach (int playerId : ids)
		{
			SCR_PlayerController controller = SCR_PlayerController.Cast(players.GetPlayerController(playerId));
			if (controller)
				controller.OYB_SendPlayerHint(text, title, SHOW_SECONDS);
		}
	}
}

modded class SCR_BaseGameMode
{
	override protected void OnGameStart()
	{
		super.OnGameStart();

		if (Replication.IsServer())
			OYB_Live.Get().Start();
	}
}
