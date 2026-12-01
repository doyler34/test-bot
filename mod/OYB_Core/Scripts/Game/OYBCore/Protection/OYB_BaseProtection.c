// Main base protection in Conflict. Each side's HQ (MOB) gets a zone:
//  - your own side's players inside it can't be hurt and can't fire;
//  - enemy players inside it are warned, and killed if they're still in it
//    GRACE seconds later. The outer WARN_BAND metres only warn.
// The zone reaches `share` of the way to the nearest other base, kept between
// `minRadius` and `maxRadius`, so it never covers a point.
//
// Optional $profile:OYB_Core/protection.json, read when a game starts:
//   { "enabled": true, "safeZone": true, "killZone": true, "share": 0.5,
//     "minRadius": 100, "maxRadius": 350, "graceSeconds": 10, "minGraphics": true }
// Admins and Game Masters are left alone.
class OYB_BaseProtection
{
	protected static const string FILE = "$profile:OYB_Core/protection.json";
	protected static const int CHECK_MS = 1000;
	protected static const int ZONES_EVERY = 30;
	protected static const float WARN_BAND = 50;
	protected static const int WARN_REPEAT_MS = 15000;

	protected static ref OYB_BaseProtection s_Instance;

	protected bool m_bEnabled;
	protected bool m_bSafeZone;
	protected bool m_bKillZone;
	protected float m_fShare;
	protected float m_fMinRadius;
	protected float m_fMaxRadius;
	protected int m_iGraceSeconds;
	protected bool m_bMinGraphics;

	protected ref array<vector> m_aZoneCentres = {};
	protected ref array<float> m_aZoneRadii = {};
	protected ref array<Faction> m_aZoneFactions = {};
	protected int m_iTicks;

	// Player id -> the character we made safe, so it can be undone on that same body.
	protected ref map<int, IEntity> m_mSafe = new map<int, IEntity>();
	// Player id -> when they first stood in an enemy kill zone.
	protected ref map<int, int> m_mTrespassSince = new map<int, int>();
	protected ref map<int, int> m_mLastWarned = new map<int, int>();

	static OYB_BaseProtection Get()
	{
		if (!s_Instance)
			s_Instance = new OYB_BaseProtection();

		return s_Instance;
	}

	bool MinGraphics()
	{
		return m_bMinGraphics;
	}

	void Load()
	{
		m_bEnabled = true;
		m_bSafeZone = true;
		m_bKillZone = true;
		m_fShare = 0.5;
		m_fMinRadius = 100;
		m_fMaxRadius = 350;
		m_iGraceSeconds = 10;
		m_bMinGraphics = true;

		bool exists;
		string text;
		if (OYB_VehicleSettings.ReadFile(FILE, exists, text) && exists && !text.Trim().IsEmpty())
		{
			JsonLoadContext context = new JsonLoadContext();
			if (context.LoadFromString(text))
			{
				context.ReadValue("enabled", m_bEnabled);
				context.ReadValue("safeZone", m_bSafeZone);
				context.ReadValue("killZone", m_bKillZone);
				context.ReadValue("share", m_fShare);
				context.ReadValue("minRadius", m_fMinRadius);
				context.ReadValue("maxRadius", m_fMaxRadius);
				context.ReadValue("graceSeconds", m_iGraceSeconds);
				context.ReadValue("minGraphics", m_bMinGraphics);
			}
			else
				PrintFormat("OYB_CORE protection: %1 isn't readable, using the defaults", FILE, level: LogLevel.WARNING);
		}

		PrintFormat("OYB_CORE protection: on %1, safe zone %2, kill zone %3, %4 of the way to the nearest base (%5-%6 m), %7 s to leave, minimum graphics %8",
			m_bEnabled, m_bSafeZone, m_bKillZone, m_fShare, m_fMinRadius, m_fMaxRadius, m_iGraceSeconds, m_bMinGraphics);

		m_aZoneCentres.Clear();
		m_aZoneRadii.Clear();
		m_aZoneFactions.Clear();
		m_mSafe.Clear();
		m_mTrespassSince.Clear();
		m_mLastWarned.Clear();
		m_iTicks = 0;

		ScriptCallQueue queue = GetGame().GetCallqueue();
		queue.Remove(Check);
		if (m_bEnabled && (m_bSafeZone || m_bKillZone))
			queue.CallLater(Check, CHECK_MS, true);
	}

	void OnDisconnected(int playerId)
	{
		Unsafe(playerId);
		m_mTrespassSince.Remove(playerId);
		m_mLastWarned.Remove(playerId);
	}

	int ZoneCount()
	{
		return m_aZoneCentres.Count();
	}

	void Zone(int i, out vector centre, out float radius, out Faction faction)
	{
		centre = m_aZoneCentres[i];
		radius = m_aZoneRadii[i];
		faction = m_aZoneFactions[i];
	}

	// The zones as text for the rings on an admin's or GM's screen:
	// "FACTION x z radius" per zone, separated by |.
	string ZonesText()
	{
		if (m_aZoneCentres.IsEmpty())
			FindZones();

		array<string> parts = {};
		for (int i = 0; i < m_aZoneCentres.Count(); i++)
		{
			vector c = m_aZoneCentres[i];
			parts.Insert(string.Format("%1 %2 %3 %4", m_aZoneFactions[i].GetFactionKey(), c[0], c[2], m_aZoneRadii[i]));
		}

		return SCR_StringHelper.Join("|", parts);
	}

	float WarnBand()
	{
		return WARN_BAND;
	}

	bool CanSeeRings(int playerId)
	{
		return Exempt(GetGame().GetPlayerManager(), playerId);
	}

	protected void FindZones()
	{
		int before = m_aZoneCentres.Count();
		m_aZoneCentres.Clear();
		m_aZoneRadii.Clear();
		m_aZoneFactions.Clear();

		SCR_GameModeCampaign campaign = SCR_GameModeCampaign.Cast(GetGame().GetGameMode());
		if (!campaign || !campaign.GetBaseManager())
			return;

		array<SCR_CampaignMilitaryBaseComponent> bases = {};
		campaign.GetBaseManager().GetBases(bases);

		foreach (SCR_CampaignMilitaryBaseComponent hq : bases)
		{
			if (!hq.IsHQ() || !hq.GetFaction())
				continue;

			vector centre = hq.GetOwner().GetOrigin();
			float nearest = float.MAX;
			foreach (SCR_CampaignMilitaryBaseComponent other : bases)
			{
				if (other == hq)
					continue;

				float distance = vector.DistanceXZ(centre, other.GetOwner().GetOrigin());
				if (distance > 1 && distance < nearest)
					nearest = distance;
			}

			float radius = m_fMaxRadius;
			if (nearest < float.MAX)
				radius = Math.Clamp(nearest * m_fShare, m_fMinRadius, m_fMaxRadius);

			m_aZoneCentres.Insert(centre);
			m_aZoneRadii.Insert(radius);
			m_aZoneFactions.Insert(hq.GetFaction());
		}

		if (m_aZoneCentres.Count() != before)
		{
			string zones;
			for (int i = 0; i < m_aZoneCentres.Count(); i++)
				zones += string.Format(" %1 %2 m at %3;", m_aZoneFactions[i].GetFactionKey(), Math.Round(m_aZoneRadii[i]), m_aZoneCentres[i]);
			PrintFormat("OYB_CORE protection: %1 main bases:%2", m_aZoneCentres.Count(), zones);
		}
	}

	protected void Check()
	{
		if (m_iTicks % ZONES_EVERY == 0 || m_aZoneCentres.IsEmpty())
			FindZones();
		m_iTicks++;

		if (m_aZoneCentres.IsEmpty())
			return;

		PlayerManager players = GetGame().GetPlayerManager();
		array<int> ids = {};
		players.GetPlayers(ids);
		int now = System.GetTickCount();

		foreach (int playerId : ids)
		{
			IEntity character = players.GetPlayerControlledEntity(playerId);
			Faction faction = SCR_FactionManager.SGetPlayerFaction(playerId);
			if (!character || !faction || IsDead(character) || Exempt(players, playerId))
			{
				Unsafe(playerId);
				m_mTrespassSince.Remove(playerId);
				continue;
			}

			vector spot = character.GetOrigin();
			bool inOwn, inEnemyKill, inEnemyWarn;
			for (int i = 0; i < m_aZoneCentres.Count(); i++)
			{
				float distance = vector.DistanceXZ(spot, m_aZoneCentres[i]);
				if (distance > m_aZoneRadii[i])
					continue;

				if (m_aZoneFactions[i] == faction)
					inOwn = true;
				else if (distance <= m_aZoneRadii[i] - WARN_BAND)
					inEnemyKill = true;
				else
					inEnemyWarn = true;
			}

			if (m_bSafeZone && inOwn)
				MakeSafe(playerId, character);
			else
				Unsafe(playerId);

			if (!m_bKillZone || (!inEnemyKill && !inEnemyWarn))
			{
				m_mTrespassSince.Remove(playerId);
				continue;
			}

			if (inEnemyWarn && !inEnemyKill)
			{
				m_mTrespassSince.Remove(playerId);
				Warn(playerId, "You're at the edge of the enemy main base. Go any further and you'll be killed.", now);
				continue;
			}

			if (!m_mTrespassSince.Contains(playerId))
			{
				m_mTrespassSince.Set(playerId, now);
				m_mLastWarned.Remove(playerId);
			}

			int left = m_iGraceSeconds - (now - m_mTrespassSince.Get(playerId)) / 1000;
			if (left > 0)
			{
				Warn(playerId, string.Format("You're inside the enemy main base. Leave within %1 seconds or you'll be killed.", left), now);
				continue;
			}

			SCR_CharacterDamageManagerComponent damage = SCR_CharacterDamageManagerComponent.Cast(character.FindComponent(SCR_CharacterDamageManagerComponent));
			if (damage)
			{
				PrintFormat("OYB_CORE protection: killed %1 inside the enemy main base", players.GetPlayerName(playerId));
				damage.Kill(Instigator.CreateInstigator(null));
			}
			m_mTrespassSince.Remove(playerId);
		}
	}

	protected void Warn(int playerId, string text, int now)
	{
		if (m_mLastWarned.Contains(playerId) && now - m_mLastWarned.Get(playerId) < WARN_REPEAT_MS)
			return;

		m_mLastWarned.Set(playerId, now);
		SCR_PlayerController controller = SCR_PlayerController.Cast(GetGame().GetPlayerManager().GetPlayerController(playerId));
		if (controller)
			controller.OYB_SendPlayerHint(text, "Main base", 8);
	}

	protected void MakeSafe(int playerId, IEntity character)
	{
		if (m_mSafe.Get(playerId) == character)
			return;

		Unsafe(playerId);
		SCR_CharacterDamageManagerComponent damage = SCR_CharacterDamageManagerComponent.Cast(character.FindComponent(SCR_CharacterDamageManagerComponent));
		if (damage)
			damage.EnableDamageHandling(false);

		m_mSafe.Set(playerId, character);
		SCR_PlayerController controller = SCR_PlayerController.Cast(GetGame().GetPlayerManager().GetPlayerController(playerId));
		if (controller)
			controller.OYB_SendSafeZone(true);
	}

	protected void Unsafe(int playerId)
	{
		if (!m_mSafe.Contains(playerId))
			return;

		IEntity character = m_mSafe.Get(playerId);
		m_mSafe.Remove(playerId);
		if (character)
		{
			SCR_CharacterDamageManagerComponent damage = SCR_CharacterDamageManagerComponent.Cast(character.FindComponent(SCR_CharacterDamageManagerComponent));
			if (damage)
				damage.EnableDamageHandling(true);
		}

		SCR_PlayerController controller = SCR_PlayerController.Cast(GetGame().GetPlayerManager().GetPlayerController(playerId));
		if (controller)
			controller.OYB_SendSafeZone(false);
	}

	protected bool IsDead(IEntity character)
	{
		SCR_CharacterDamageManagerComponent damage = SCR_CharacterDamageManagerComponent.Cast(character.FindComponent(SCR_CharacterDamageManagerComponent));
		return !damage || damage.GetState() == EDamageState.DESTROYED;
	}

	protected bool Exempt(PlayerManager players, int playerId)
	{
		return players.HasPlayerRole(playerId, EPlayerRole.ADMINISTRATOR) || players.HasPlayerRole(playerId, EPlayerRole.SESSION_ADMINISTRATOR)
			|| players.HasPlayerRole(playerId, EPlayerRole.GAME_MASTER);
	}
}

// On the player's game: no firing while inside your own main base.
class OYB_SafeZone
{
	protected static ref OYB_SafeZone s_Instance;

	protected bool m_bInside;

	static OYB_SafeZone Get()
	{
		if (!s_Instance)
			s_Instance = new OYB_SafeZone();

		return s_Instance;
	}

	bool Inside()
	{
		return m_bInside;
	}

	void Set(bool inside)
	{
		m_bInside = inside;
		if (inside)
			SCR_HintManagerComponent.ShowCustomHint("You're in your main base: you can't be hurt here, and weapons are safe until you leave.", "Main base", 6);
	}
}

modded class SCR_PlayerController
{
	void OYB_SendSafeZone(bool inside)
	{
		if (GetGame().GetPlayerController() == this)
			OYB_RpcDo_SafeZone(inside);
		else
			Rpc(OYB_RpcDo_SafeZone, inside);
	}

	[RplRpc(RplChannel.Reliable, RplRcver.Owner)]
	protected void OYB_RpcDo_SafeZone(bool inside)
	{
		OYB_SafeZone.Get().Set(inside);
	}
}

modded class SCR_BaseGameMode
{
	override protected void OnGameStart()
	{
		super.OnGameStart();

		if (Replication.IsServer())
			OYB_BaseProtection.Get().Load();
	}

	override protected void OnPlayerDisconnected(int playerId, KickCauseCode cause, int timeout)
	{
		super.OnPlayerDisconnected(playerId, cause, timeout);

		if (Replication.IsServer())
			OYB_BaseProtection.Get().OnDisconnected(playerId);
	}

	// The game mode sets the local player's weapon controls every frame, so the
	// safe zone has to go on after it, every frame too.
	override protected void SetLocalControls(bool enabled)
	{
		super.SetLocalControls(enabled);

		if (!OYB_SafeZone.Get().Inside())
			return;

		PlayerController controller = GetGame().GetPlayerController();
		ChimeraCharacter character;
		if (controller)
			character = ChimeraCharacter.Cast(controller.GetControlledEntity());
		if (character && character.GetCharacterController())
			character.GetCharacterController().SetDisableWeaponControls(true);
	}
}
