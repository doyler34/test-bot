// Enemy radios can't be kept in a saved kit. A radio taken from the other side
// (any item with a radio that's in another faction's item list and not in the
// player's own) used to stay in an OYB saved loadout and the respawn kit, so a
// player could spawn with it every life and listen to the enemy. Now:
//  - saving an OYB loadout with one on you is refused, with the radio named;
//  - loading an OYB loadout that already has one (saved before this) is refused;
//  - the game's own respawn-kit save (the arsenal's "Save loadout" action, and
//    the respawn kit OYB sets after a save or load) is refused too.
// Picking one up and using it during the life it was taken stays possible.
class OYB_EnemyRadios
{
	// Names of the enemy radios the character carries (empty: none).
	static array<string> Carried(IEntity character, Faction faction)
	{
		array<string> names = {};
		if (!character || !faction)
			return names;

		SCR_InventoryStorageManagerComponent inventory = SCR_InventoryStorageManagerComponent.Cast(character.FindComponent(SCR_InventoryStorageManagerComponent));
		if (!inventory)
			return names;

		array<IEntity> items = {};
		inventory.GetItems(items);
		foreach (IEntity item : items)
		{
			if (!item || !item.FindComponent(BaseRadioComponent))
				continue;

			EntityPrefabData prefabData = item.GetPrefabData();
			if (prefabData && IsEnemy(prefabData.GetPrefabName(), faction))
				names.Insert(Name(prefabData.GetPrefabName()));
		}

		return names;
	}

	// Enemy radios among a list of prefabs (a saved kit).
	static array<string> InPrefabs(notnull array<ResourceName> prefabs, Faction faction)
	{
		array<string> names = {};
		foreach (ResourceName prefab : prefabs)
		{
			if (IsRadio(prefab) && IsEnemy(prefab, faction))
				names.Insert(Name(prefab));
		}

		return names;
	}

	// In another faction's item list and not in this faction's.
	static bool IsEnemy(ResourceName prefab, Faction faction)
	{
		SCR_Faction own = SCR_Faction.Cast(faction);
		if (!own)
			return false;

		SCR_EntityCatalog ownItems = own.GetFactionEntityCatalogOfType(EEntityCatalogType.ITEM, false);
		if (ownItems && ownItems.GetEntryWithPrefab(prefab))
			return false;

		FactionManager factions = GetGame().GetFactionManager();
		if (!factions)
			return false;

		array<Faction> all = {};
		factions.GetFactionsList(all);
		foreach (Faction other : all)
		{
			SCR_Faction otherFaction = SCR_Faction.Cast(other);
			if (!otherFaction || otherFaction == own)
				continue;

			SCR_EntityCatalog items = otherFaction.GetFactionEntityCatalogOfType(EEntityCatalogType.ITEM, false);
			if (items && items.GetEntryWithPrefab(prefab))
				return true;
		}

		return false;
	}

	protected static bool IsRadio(ResourceName prefab)
	{
		Resource resource = Resource.Load(prefab);
		if (!resource || !resource.IsValid())
			return false;

		IEntitySource source = SCR_BaseContainerTools.FindEntitySource(resource);
		if (!source)
			return false;

		for (int i = 0; i < source.GetComponentCount(); i++)
		{
			IEntityComponentSource component = source.GetComponent(i);
			if (component && component.GetClassName().ToType() && component.GetClassName().ToType().IsInherited(BaseRadioComponent))
				return true;
		}

		return false;
	}

	protected static string Name(ResourceName prefab)
	{
		string name = OYB_ArsenalSettings.Get().GetDisplayName(prefab);
		if (name.IsEmpty())
			name = FilePath.StripExtension(FilePath.StripPath(prefab.GetPath()));

		return name;
	}
}

// The game's respawn-kit save: refused while an enemy radio is carried.
modded class SCR_ArsenalManagerComponent
{
	override protected bool CanSaveLoadout(int playerId, notnull GameEntity characterEntity, Faction characterFaction, SCR_ArsenalComponent arsenalComponent, bool sendNotificationOnFailed)
	{
		if (!super.CanSaveLoadout(playerId, characterEntity, characterFaction, arsenalComponent, sendNotificationOnFailed))
			return false;

		array<string> radios = OYB_EnemyRadios.Carried(characterEntity, characterFaction);
		if (radios.IsEmpty())
			return true;

		PrintFormat("OYB_ARSENAL respawn kit refused for player %1: enemy radio %2", playerId, SCR_StringHelper.Join(", ", radios));
		if (sendNotificationOnFailed)
		{
			SCR_PlayerController controller = SCR_PlayerController.Cast(GetGame().GetPlayerManager().GetPlayerController(playerId));
			if (controller)
				controller.OYB_TellLoadout(string.Format("Kit not saved: enemy radio (%1). Drop it first.", SCR_StringHelper.Join(", ", radios)));
		}

		return false;
	}
}
