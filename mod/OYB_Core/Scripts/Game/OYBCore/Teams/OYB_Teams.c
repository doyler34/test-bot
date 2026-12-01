// Team balance and the team-select kick. Optional $profile:OYB_Core/teams.json,
// read when a game starts:
//   { "maxGap": 3, "balanceFactions": ["US", "USSR"],
//     "teamSelectMinutes": 5, "teamSelectMinPlayers": 90 }
//
// Balance: a player can't join one of the balanced sides when it already has
// maxGap or more players than the smallest of the others. FIA and anything not
// listed are left to the normal side caps. maxGap 0 turns it off.
//
// Team select: once teamSelectMinPlayers or more are on, anyone still without a
// side teamSelectMinutes after joining is warned a minute before, then kicked,
// to free the slot. teamSelectMinutes 0 turns it off.
//
// Admins and Game Masters are left alone by both.
class OYB_Teams
{
	protected static const string FILE = "$profile:OYB_Core/teams.json";
	protected static const int CHECK_MS = 15000;
	protected static const int WARN_BEFORE_MS = 60000;

	protected static ref OYB_Teams s_Instance;

	protected int m_iMaxGap;
	protected ref array<string> m_aBalanced = {};
	protected int m_iTeamSelectMinutes;
	protected int m_iTeamSelectMinPlayers;

	protected ref map<int, int> m_mNoSideSince = new map<int, int>();
	protected ref map<int, bool> m_mWarned = new map<int, bool>();

	static OYB_Teams Get()
	{
		if (!s_Instance)
			s_Instance = new OYB_Teams();

		return s_Instance;
	}

	void Load()
	{
		m_iMaxGap = 3;
		m_aBalanced = {"US", "USSR"};
		m_iTeamSelectMinutes = 5;
		m_iTeamSelectMinPlayers = 90;

		bool exists;
		string text;
		if (OYB_VehicleSettings.ReadFile(FILE, exists, text) && exists && !text.Trim().IsEmpty())
		{
			JsonLoadContext context = new JsonLoadContext();
			if (context.LoadFromString(text))
			{
				context.ReadValue("maxGap", m_iMaxGap);
				context.ReadValue("balanceFactions", m_aBalanced);
				context.ReadValue("teamSelectMinutes", m_iTeamSelectMinutes);
				context.ReadValue("teamSelectMinPlayers", m_iTeamSelectMinPlayers);
			}
			else
				PrintFormat("OYB_CORE teams: %1 isn't readable, using the defaults", FILE, level: LogLevel.WARNING);
		}

		string sides;
		foreach (string key : m_aBalanced)
			sides += " " + key;
		PrintFormat("OYB_CORE teams: balance gap %1 (0 is off) between%2, team-select kick after %3 minutes (0 is off) with %4 or more on",
			m_iMaxGap, sides, m_iTeamSelectMinutes, m_iTeamSelectMinPlayers);

		m_mNoSideSince.Clear();
		m_mWarned.Clear();
		ScriptCallQueue queue = GetGame().GetCallqueue();
		queue.Remove(CheckTeamSelect);
		if (m_iTeamSelectMinutes > 0)
			queue.CallLater(CheckTeamSelect, CHECK_MS, true);
	}

	// Empty when the player may join `faction`, otherwise why not.
	string Refusal(int playerId, Faction faction)
	{
		if (m_iMaxGap <= 0 || !faction || Exempt(playerId) || !m_aBalanced.Contains(faction.GetFactionKey()))
			return string.Empty;

		SCR_FactionManager factions = SCR_FactionManager.Cast(GetGame().GetFactionManager());
		if (!factions)
			return string.Empty;

		int joining = factions.GetFactionPlayerCount(faction);
		int smallest = int.MAX;
		string smallestName;
		foreach (string key : m_aBalanced)
		{
			Faction other = factions.GetFactionByKey(key);
			if (!other || other == faction)
				continue;

			int count = factions.GetFactionPlayerCount(other);
			if (SCR_FactionManager.SGetPlayerFaction(playerId) == other)
				count--;
			if (count < smallest)
			{
				smallest = count;
				smallestName = other.GetFactionName();
			}
		}

		if (smallest == int.MAX || joining - smallest < m_iMaxGap)
			return string.Empty;

		return string.Format("%1 has %2 players and %3 has %4. Join %3 or wait for the sides to even out.",
			faction.GetFactionName(), joining, smallestName, smallest);
	}

	void OnDisconnected(int playerId)
	{
		m_mNoSideSince.Remove(playerId);
		m_mWarned.Remove(playerId);
	}

	protected void CheckTeamSelect()
	{
		PlayerManager players = GetGame().GetPlayerManager();
		array<int> ids = {};
		int count = players.GetPlayers(ids);
		int now = System.GetTickCount();
		int limit = m_iTeamSelectMinutes * 60000;

		foreach (int playerId : ids)
		{
			if (SCR_FactionManager.SGetPlayerFaction(playerId) || Exempt(playerId))
			{
				OnDisconnected(playerId);
				continue;
			}

			if (!m_mNoSideSince.Contains(playerId))
				m_mNoSideSince.Set(playerId, now);

			if (count < m_iTeamSelectMinPlayers)
				continue;

			int waited = now - m_mNoSideSince.Get(playerId);
			if (waited >= limit)
			{
				PrintFormat("OYB_CORE teams: kicked %1 for not picking a side in %2 minutes", players.GetPlayerName(playerId), m_iTeamSelectMinutes);
				OnDisconnected(playerId);
				players.KickPlayer(playerId, PlayerManagerKickReason.KICK);
			}
			else if (waited >= limit - WARN_BEFORE_MS && !m_mWarned.Contains(playerId))
			{
				m_mWarned.Set(playerId, true);
				SCR_PlayerController controller = SCR_PlayerController.Cast(players.GetPlayerController(playerId));
				if (controller)
					controller.OYB_SendPlayerHint("The server is full. Pick a side within 1 minute or you'll be kicked to free the slot.", "Pick a side", 20);
			}
		}
	}

	protected bool Exempt(int playerId)
	{
		PlayerManager players = GetGame().GetPlayerManager();
		return players.HasPlayerRole(playerId, EPlayerRole.ADMINISTRATOR) || players.HasPlayerRole(playerId, EPlayerRole.SESSION_ADMINISTRATOR)
			|| players.HasPlayerRole(playerId, EPlayerRole.GAME_MASTER);
	}
}

modded class SCR_PlayerFactionAffiliationComponent
{
	override protected bool CanRequestFaction_S(Faction faction)
	{
		if (!super.CanRequestFaction_S(faction))
			return false;

		PlayerController controller = PlayerController.Cast(GetOwner());
		if (!controller)
			return true;

		string refusal = OYB_Teams.Get().Refusal(controller.GetPlayerId(), faction);
		if (refusal.IsEmpty())
			return true;

		SCR_PlayerController scripted = SCR_PlayerController.Cast(controller);
		if (scripted)
			scripted.OYB_SendPlayerHint(refusal, "Sides are uneven", 10);
		return false;
	}
}

modded class SCR_BaseGameMode
{
	override protected void OnGameStart()
	{
		super.OnGameStart();

		if (Replication.IsServer())
			OYB_Teams.Get().Load();
	}

	override protected void OnPlayerDisconnected(int playerId, KickCauseCode cause, int timeout)
	{
		super.OnPlayerDisconnected(playerId, cause, timeout);

		if (Replication.IsServer())
			OYB_Teams.Get().OnDisconnected(playerId);
	}
}
