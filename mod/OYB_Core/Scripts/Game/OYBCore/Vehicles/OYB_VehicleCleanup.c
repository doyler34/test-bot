// Clears out dumped vehicles once the map gets crowded: when the vehicle bar a
// Game Master sees bottom right goes over `abovePercent` %. That bar is every
// vehicle and static gun on the map against the GM vehicle budget (`budgetMax`,
// 50 in the game's EditorManager prefab). Over it, vehicles that have been, for
// `minutes` in a row, empty, more than `playerDistance` m from every player and
// more than `baseDistance` m from every base are removed, the ones left longest
// first, until the bar is back down.
// Wrecks go sooner, whatever the bar says: a destroyed vehicle with no player
// within `wreckPlayerDistance` m for `wreckMinutes` is removed, bases included.
// Optional $profile:OYB_Core/cleanup.json, read when a game starts:
//   { "abovePercent": 600, "budgetMax": 50, "minutes": 30, "playerDistance": 800, "baseDistance": 300,
//     "wreckMinutes": 5, "wreckPlayerDistance": 200 }
// minutes 0 turns the abandoned rule off, wreckMinutes 0 the wreck rule.
class OYB_VehicleCleanup
{
	protected static const string FILE = "$profile:OYB_Core/cleanup.json";
	protected static const int CHECK_MS = 60000;

	protected static ref OYB_VehicleCleanup s_Instance;

	protected int m_iAbovePercent;
	protected int m_iBudgetMax;
	protected int m_iMinutes;
	protected float m_fPlayerDistance;
	protected float m_fBaseDistance;
	protected int m_iWreckMinutes;
	protected float m_fWreckPlayerDistance;

	// Vehicle -> when it was first seen left alone.
	protected ref map<IEntity, int> m_mAloneSince = new map<IEntity, int>();
	// Wreck -> when it was first seen with nobody near.
	protected ref map<IEntity, int> m_mWreckSince = new map<IEntity, int>();
	protected ref array<IEntity> m_aFound = {};
	protected ref array<vector> m_aPlayers = {};
	protected ref array<vector> m_aBases = {};

	static OYB_VehicleCleanup Get()
	{
		if (!s_Instance)
			s_Instance = new OYB_VehicleCleanup();

		return s_Instance;
	}

	void Load()
	{
		m_iAbovePercent = 600;
		m_iBudgetMax = 50;
		m_iMinutes = 30;
		m_fPlayerDistance = 800;
		m_fBaseDistance = 300;
		m_iWreckMinutes = 5;
		m_fWreckPlayerDistance = 200;

		bool exists;
		string text;
		if (OYB_VehicleSettings.ReadFile(FILE, exists, text) && exists && !text.Trim().IsEmpty())
		{
			JsonLoadContext context = new JsonLoadContext();
			if (context.LoadFromString(text))
			{
				context.ReadValue("abovePercent", m_iAbovePercent);
				context.ReadValue("budgetMax", m_iBudgetMax);
				context.ReadValue("minutes", m_iMinutes);
				context.ReadValue("playerDistance", m_fPlayerDistance);
				context.ReadValue("baseDistance", m_fBaseDistance);
				context.ReadValue("wreckMinutes", m_iWreckMinutes);
				context.ReadValue("wreckPlayerDistance", m_fWreckPlayerDistance);
			}
			else
				PrintFormat("OYB_CORE cleanup: %1 isn't readable, using the defaults", FILE, level: LogLevel.WARNING);
		}

		PrintFormat("OYB_CORE cleanup: over %1%% of the GM vehicle budget (%2), ones abandoned %3 minutes (0 is off), %4 m from players and %5 m from bases are removed",
			m_iAbovePercent, m_iBudgetMax, m_iMinutes, m_fPlayerDistance, m_fBaseDistance);
		PrintFormat("OYB_CORE cleanup: wrecks go after %1 minutes (0 is off) with no player within %2 m", m_iWreckMinutes, m_fWreckPlayerDistance);

		m_mAloneSince.Clear();
		m_mWreckSince.Clear();
		ScriptCallQueue queue = GetGame().GetCallqueue();
		queue.Remove(Check);
		if (m_iMinutes > 0 || m_iWreckMinutes > 0)
			queue.CallLater(Check, CHECK_MS, true);
	}

	protected bool Collect(IEntity entity)
	{
		if (Vehicle.Cast(entity))
			m_aFound.Insert(entity);
		return true;
	}

	protected bool OnlyVehicles(IEntity entity)
	{
		return Vehicle.Cast(entity) != null;
	}

	protected void Check()
	{
		m_aPlayers.Clear();
		PlayerManager players = GetGame().GetPlayerManager();
		array<int> ids = {};
		players.GetPlayers(ids);
		foreach (int playerId : ids)
		{
			IEntity body = players.GetPlayerControlledEntity(playerId);
			if (body)
				m_aPlayers.Insert(body.GetOrigin());
		}

		m_aBases.Clear();
		SCR_MilitaryBaseSystem baseSystem = SCR_MilitaryBaseSystem.GetInstance();
		if (baseSystem)
		{
			array<SCR_MilitaryBaseComponent> bases = {};
			baseSystem.GetBases(bases);
			foreach (SCR_MilitaryBaseComponent base : bases)
				m_aBases.Insert(base.GetOwner().GetOrigin());
		}

		m_aFound.Clear();
		vector mins, maxs;
		GetGame().GetWorld().GetBoundBox(mins, maxs);
		vector centre = (mins + maxs) * 0.5;
		float radius = vector.Distance(mins, maxs) * 0.5;
		GetGame().GetWorld().QueryEntitiesBySphere(centre, radius, Collect, OnlyVehicles, EQueryEntitiesFlags.DYNAMIC);

		int now = System.GetTickCount();
		RemoveWrecks(now);
		if (m_iMinutes <= 0)
			return;

		int limit = m_iMinutes * 60000;
		map<IEntity, int> stillAlone = new map<IEntity, int>();
		array<IEntity> due = {};
		array<int> dueSince = {};

		foreach (IEntity entity : m_aFound)
		{
			Vehicle vehicle = Vehicle.Cast(entity);
			if (!vehicle || vehicle.IsOccupied() || Near(vehicle.GetOrigin(), m_aPlayers, m_fPlayerDistance)
				|| Near(vehicle.GetOrigin(), m_aBases, m_fBaseDistance))
				continue;

			int since = now;
			if (m_mAloneSince.Contains(entity))
				since = m_mAloneSince.Get(entity);
			stillAlone.Set(entity, since);

			if (now - since < limit)
				continue;

			// Longest abandoned first.
			int at = 0;
			while (at < dueSince.Count() && dueSince[at] <= since)
				at++;
			due.InsertAt(entity, at);
			dueSince.InsertAt(since, at);
		}

		m_mAloneSince = stillAlone;
		int used = VehicleBudgetUsed();
		int allowed = m_iBudgetMax * m_iAbovePercent / 100;
		int over = used - allowed;
		if (over <= 0 || due.IsEmpty() || m_iBudgetMax <= 0)
			return;

		int removed;
		foreach (IEntity entity : due)
		{
			if (over <= 0)
				break;

			over -= Cost(entity);
			PrintFormat("OYB_CORE cleanup: removed an abandoned %1 at %2", entity.GetPrefabData().GetPrefabName(), entity.GetOrigin());
			m_mAloneSince.Remove(entity);
			SCR_EntityHelper.DeleteEntityAndChildren(entity);
			removed++;
		}

		PrintFormat("OYB_CORE cleanup: GM vehicle budget at %1%% (%2 of %3), over %4%%, so %5 abandoned vehicles removed",
			used * 100 / m_iBudgetMax, used, m_iBudgetMax, m_iAbovePercent, removed);
	}

	protected bool Wrecked(IEntity entity)
	{
		DamageManagerComponent damage = DamageManagerComponent.Cast(entity.FindComponent(DamageManagerComponent));
		return damage && damage.IsDestroyed();
	}

	protected void RemoveWrecks(int now)
	{
		if (m_iWreckMinutes <= 0)
			return;

		int limit = m_iWreckMinutes * 60000;
		map<IEntity, int> still = new map<IEntity, int>();
		array<IEntity> kept = {};
		int removed;
		foreach (IEntity entity : m_aFound)
		{
			if (!entity)
				continue;

			if (!Wrecked(entity) || Near(entity.GetOrigin(), m_aPlayers, m_fWreckPlayerDistance))
			{
				kept.Insert(entity);
				continue;
			}

			int since = now;
			if (m_mWreckSince.Contains(entity))
				since = m_mWreckSince.Get(entity);
			if (now - since < limit)
			{
				still.Set(entity, since);
				kept.Insert(entity);
				continue;
			}

			PrintFormat("OYB_CORE cleanup: removed the wreck of a %1 at %2", entity.GetPrefabData().GetPrefabName(), entity.GetOrigin());
			m_mAloneSince.Remove(entity);
			SCR_EntityHelper.DeleteEntityAndChildren(entity);
			removed++;
		}

		m_mWreckSince = still;
		m_aFound.Copy(kept);
		if (removed > 0)
			PrintFormat("OYB_CORE cleanup: %1 wrecks removed", removed);
	}

	// What the GM's vehicle bar counts, for the whole map.
	protected int VehicleBudgetUsed()
	{
		SCR_EditableEntityCore core = SCR_EditableEntityCore.Cast(SCR_EditableEntityCore.GetInstance(SCR_EditableEntityCore));
		SCR_EditableEntityCoreBudgetSetting budget;
		if (!core || !core.GetBudget(EEditableEntityBudget.VEHICLES, budget) || !budget)
			return m_aFound.Count();

		return budget.GetCurrentBudget();
	}

	protected int Cost(IEntity entity)
	{
		SCR_EditableEntityComponent editable = SCR_EditableEntityComponent.Cast(entity.FindComponent(SCR_EditableEntityComponent));
		array<ref SCR_EntityBudgetValue> costs = {};
		if (editable && editable.GetEntityBudgetCost(costs, entity))
		{
			foreach (SCR_EntityBudgetValue cost : costs)
			{
				if (cost.GetBudgetType() == EEditableEntityBudget.VEHICLES)
					return Math.Max(cost.GetBudgetValue(), 1);
			}
		}
		return 1;
	}

	protected bool Near(vector spot, array<vector> places, float distance)
	{
		float limit = distance * distance;
		foreach (vector place : places)
		{
			if (vector.DistanceSqXZ(spot, place) <= limit)
				return true;
		}
		return false;
	}
}

modded class SCR_BaseGameMode
{
	override protected void OnGameStart()
	{
		super.OnGameStart();

		if (Replication.IsServer())
			OYB_VehicleCleanup.Get().Load();
	}
}
